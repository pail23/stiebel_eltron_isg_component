"""Parsing of ISG info/diagnosis pages and the catalog of all values.

The ISG renders every value page as one or more ``<table class="info">``
blocks: a ``<th>`` heading followed by ``key``/``value`` rows. Which rows are
present depends on the heat pump model, the controller generation (WPM 3i,
WPM4/WPMsystem, LWZ, ...) and on the current operating state: rows of
components that are switched off or not detected may simply be missing, and
status pages only list the items that are currently "on".

This module therefore never assumes a row exists. It parses whatever is on
the page into a nested ``{table heading: {row label: raw value}}`` mapping
and resolves the catalog below against it. Missing rows yield no value.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import re
from typing import Any

import bs4
from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntityDescription,
)
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfPressure,
    UnitOfTemperature,
    UnitOfTime,
    UnitOfVolumeFlowRate,
)

from .const import (
    AUXILIARY_HEATER_STATUS_KEY,
    BOOSTER_HEATER_1_STATUS_KEY,
    BOOSTER_HEATER_2_STATUS_KEY,
    COMPRESSOR_STARTS_KEY,
    COMPRESSOR_STATUS_KEY,
    CREATE_KEYS_KEY,
    DEFROST_STATUS_KEY,
    DHW_TEMPERATURE_KEY,
    DIAGNOSIS_ANALYSIS_PATH,
    DIAGNOSIS_HEAT_PUMP_STATUS_PATH,
    DIAGNOSIS_SYSTEM_STATUS_PATH,
    FLOW_TEMPERATURE_KEY,
    HEATING_KEY,
    ICON_ON_SRC,
    INFO_HEATPUMP_PATH,
    INFO_SYSTEM_PATH,
    LANGUAGE_DIV_CLASS,
    OUTSIDE_TEMPERATURE_KEY,
    POWER_CONSUMPTION_DHW_KEY,
    POWER_CONSUMPTION_KEY,
    ROOM_HUMIDITY_KEY,
    ROOM_TEMPERATURE_KEY,
    TARGET_DHW_TEMPERATURE_KEY,
    TARGET_FLOW_TEMPERATURE_KEY,
    TOTAL_HEATING_KEY,
    TOTAL_POWER_CONSUMPTION_DHW_KEY,
    TOTAL_POWER_CONSUMPTION_KEY,
)
from .isg_labels import DE, ROW_LABELS, TABLE_LABELS, VERSION_LABELS, candidates
from .isg_messages import MESSAGE_TEXTS_DE

# Logical page names, resolved to "?s=x,y" paths per device
PAGE_INFO_SYSTEM = "info_system"
PAGE_INFO_HEATPUMP = "info_heatpump"
PAGE_DIAGNOSIS_SYSTEM_STATUS = "diagnosis_system_status"
PAGE_DIAGNOSIS_HEAT_PUMP_STATUS = "diagnosis_heat_pump_status"
PAGE_DIAGNOSIS_ANALYSIS = "diagnosis_analysis"
# slow pages: read every few minutes only (see SLOW_PAGES)
PAGE_DIAGNOSIS_SYSTEM = "diagnosis_system"
PAGE_ENERGY_BALANCE = "energy_balance"
PAGE_MESSAGES = "messages"
SLOW_PAGES = frozenset({PAGE_DIAGNOSIS_SYSTEM, PAGE_ENERGY_BALANCE, PAGE_MESSAGES})
# menu ids of pages that are only used if the menu lists them
_OPTIONAL_PAGE_PATHS = {
    PAGE_DIAGNOSIS_SYSTEM_STATUS: DIAGNOSIS_SYSTEM_STATUS_PATH,
    PAGE_DIAGNOSIS_HEAT_PUMP_STATUS: DIAGNOSIS_HEAT_PUMP_STATUS_PATH,
    PAGE_ENERGY_BALANCE: "/?s=1,8",
    PAGE_MESSAGES: "/?s=2,9",
}

DEFAULT_PAGES: dict[str, str] = {
    PAGE_INFO_SYSTEM: INFO_SYSTEM_PATH,
    PAGE_INFO_HEATPUMP: INFO_HEATPUMP_PATH,
    PAGE_DIAGNOSIS_SYSTEM_STATUS: DIAGNOSIS_SYSTEM_STATUS_PATH,
    PAGE_DIAGNOSIS_HEAT_PUMP_STATUS: DIAGNOSIS_HEAT_PUMP_STATUS_PATH,
    PAGE_DIAGNOSIS_ANALYSIS: DIAGNOSIS_ANALYSIS_PATH,
}

# menu label of Diagnosis > System; IT/ES "SISTEMA", HU "RENDSZER", FI
# "JÄRJESTELMÄ", every other language "SYSTEM" (FR "SYSTÈME", NL "SYSTEEM")
_SYSTEM_PAGE_LABELS = {
    "SYSTEM",
    "SYSTÈME",
    "SYSTEME",
    "SYSTEEM",
    "SISTEMA",
    "RENDSZER",
    "JÄRJESTELMÄ",
}
_PATH_RE = re.compile(r"^/?(\?s=\d+(?:,\d+)?)$")
_DASHES_RE = re.compile("[\u2010-\u2015]")
_SPACES_RE = re.compile(r"\s+")
_NUMBER_RE = re.compile(r"^\s*(-?\d+(?:[.,]\d+)?)\s*(.*?)\s*$")

PageTables = dict[str, dict[str, str | bool]]
ValueFn = Callable[[dict[str, PageTables], str | None], Any]


def _normalize_path(href: str) -> str | None:
    match = _PATH_RE.match(href.strip())
    return "/" + match.group(1) if match else None


def discover_pages(page_content: str) -> dict[str, str]:
    """Resolve logical page names to ``?s=`` paths using the navigation menu.

    The menu ids differ between controller generations (e.g. INFO > HEAT PUMP
    is ``?s=1,1`` on WPM4 but ``?s=1,2`` on WPM 3i), so they are read from
    the menu instead of being hard-coded. The lookup is language independent:

    * the first two entries of menu group 1 (INFO) are SYSTEM and HEAT PUMP,
    * status, energy balance and message pages are only used if their
      default id exists in the menu,
    * the analysis page is located by its label containing "ANALY".

    Pages that cannot be found are left out; callers fall back to
    :data:`DEFAULT_PAGES` only when the menu could not be read at all.
    """
    soup = bs4.BeautifulSoup(page_content, "html.parser")
    links: list[tuple[str, str]] = []
    for anchor in soup.find_all("a", href=True):
        path = _normalize_path(str(anchor["href"]))
        if path and all(path != known for _, known in links):
            links.append((anchor.get_text(strip=True).upper(), path))

    if not links:
        return dict(DEFAULT_PAGES)

    pages: dict[str, str] = {}
    info_paths = [path for _, path in links if path.startswith("/?s=1,")]
    if info_paths:
        pages[PAGE_INFO_SYSTEM] = info_paths[0]
    if len(info_paths) > 1:
        pages[PAGE_INFO_HEATPUMP] = info_paths[1]

    known_paths = {path for _, path in links}
    pages.update({
        page: path for page, path in _OPTIONAL_PAGE_PATHS.items() if path in known_paths
    })

    for label, path in links:
        if path.startswith("/?s=2,") and "ANALY" in label:
            pages[PAGE_DIAGNOSIS_ANALYSIS] = path
        # WPM4: ?s=2,7, WPM 3i: ?s=2,1. English menus call the status page
        # ?s=2,0 "SYSTEM" as well, so pages already assigned are skipped.
        if (
            path.startswith("/?s=2,")
            and label in _SYSTEM_PAGE_LABELS
            and path not in pages.values()
        ):
            pages.setdefault(PAGE_DIAGNOSIS_SYSTEM, path)

    return pages


def parse_tables(page_content: str) -> PageTables:
    """Parse all ``info`` tables of a page into ``{heading: {label: value}}``.

    Values are the raw strings as shown (e.g. ``"21,6°C"``); status icons
    become ``True`` (on) / ``False`` (other icon). Tables without heading or
    rows, rows without value cells and nested layout tables are tolerated.
    """
    soup = bs4.BeautifulSoup(page_content, "html.parser")
    result: PageTables = {}

    for table in soup.find_all("table"):
        heading_cell = table.find("th")
        heading = heading_cell.get_text(strip=True).upper() if heading_cell else ""
        rows = result.setdefault(heading, {})

        for row in table.find_all("tr"):
            if row.find_parent("table") is not table:
                continue  # belongs to a nested table
            cells = row.find_all("td", recursive=False)
            if len(cells) < 2:
                continue
            # English pages write "1\u201324 h" (en dash), German ones "1-24 h"
            label = _DASHES_RE.sub("-", cells[0].get_text(" ", strip=True).upper())
            # some pages write "TEMPERATURE  CONSIGNE" with two spaces
            label = _SPACES_RE.sub(" ", label)
            if not label:
                continue
            icon = cells[1].find("img")
            if icon is not None and icon.get("src"):
                rows[label] = ICON_ON_SRC in str(icon["src"])
            else:
                rows[label] = cells[1].get_text(strip=True)

    return {heading: rows for heading, rows in result.items() if rows}


MESSAGES_TABLE = "_MESSAGES"


def parse_message_list(page_content: str) -> PageTables:
    """Parse Diagnosis > Message list into its latest entry.

    The page is a table of number, message code, heat pump, date and time,
    newest first. Returned as ``{"_MESSAGES": {"CODE": .., "TIME": .., "COUNT": ..}}``
    so it fits the tables of the other pages.
    """
    soup = bs4.BeautifulSoup(page_content, "html.parser")
    entries = []
    for row in soup.find_all("tr"):
        cells = [cell.get_text(strip=True) for cell in row.find_all("td")]
        if len(cells) >= 5 and cells[0].isdigit() and cells[1].isdigit():
            entries.append(cells)
    if not entries:
        return {MESSAGES_TABLE: {"COUNT": "0"}}
    latest = entries[0]
    return {
        MESSAGES_TABLE: {
            "CODE": latest[1],
            "TIME": f"{latest[3]} {latest[4]}",
            "COUNT": str(len(entries)),
        }
    }


def parse_number(raw: str | bool | None) -> tuple[float | None, str]:
    """Split an ISG value like ``"-12,3°C"`` into ``(-12.3, "°C")``."""
    if not isinstance(raw, str):
        return None, ""
    match = _NUMBER_RE.match(raw)
    if not match:
        return None, ""
    return float(match.group(1).replace(",", ".")), match.group(2)


_ENERGY_FACTORS_TO_KWH = {"WH": 0.001, "KWH": 1.0, "MWH": 1000.0}


def _to_kwh(value: float, unit: str) -> float | None:
    factor = _ENERGY_FACTORS_TO_KWH.get(unit.upper())
    return None if factor is None else round(value * factor, 3)


HTML_LANG_TO_LANGUAGE = {
    "de": "DEUTSCH",
    "en": "ENGLISH",
    "fr": "FRANÇAIS",
    "nl": "NEDERLANDS",
}


def detect_language(page_content: str) -> str | None:
    """Return the ISG UI language as shown in its header (e.g. "DEUTSCH").

    Firmware without a language selector (v4.0.0) only sets ``<html lang>``.
    The header wins: ISG connect keeps ``lang="de"`` in every language.
    """
    soup = bs4.BeautifulSoup(page_content, "html.parser")
    div = soup.find("div", class_=LANGUAGE_DIV_CLASS)
    text = div.get_text(strip=True).upper() if div else ""
    if text:
        return text
    html = soup.find("html")
    lang_attr = str(html.get("lang", "")) if html else ""
    return HTML_LANG_TO_LANGUAGE.get(lang_attr[:2].lower())


@dataclass(frozen=True, kw_only=True)
class IsgValueMixin:
    """Where a value is shown on the ISG.

    It is located by logical page, optionally a table (key into
    ``isg_labels.TABLE_LABELS``) and its row label (``isg_labels.ROW_LABELS``
    under the entity key). The entity name comes from the integration
    translations via ``translation_key``.
    """

    pages: tuple[str, ...]
    table: str | None = None

    def find_raw(
        self, key: str, data: dict[str, PageTables], language: str | None
    ) -> str | bool | None:
        """Return the raw cell value, or None if the row is not shown."""
        row_labels = candidates(ROW_LABELS[key], language)
        table_labels = (
            candidates(TABLE_LABELS[self.table], language) if self.table else ()
        )
        for page in self.pages:
            for heading, rows in data.get(page, {}).items():
                if table_labels and heading not in table_labels:
                    continue
                for label in row_labels:
                    if label in rows:
                        return rows[label]
        return None


@dataclass(frozen=True, kw_only=True)
class IsgSensorDescription(SensorEntityDescription, IsgValueMixin):
    """A value shown on the ISG (numeric unless ``value_fn`` says otherwise)."""

    # convert energy values (Wh/kWh/MWh) to kWh
    energy: bool = False
    # values that are not a single labelled row (versions, status lists, ...)
    value_fn: ValueFn | None = None

    def extract(
        self, data: dict[str, PageTables], language: str | None
    ) -> float | str | None:
        """Return the value, or None if the row is not shown right now."""
        if self.value_fn is not None:
            result: float | str | None = self.value_fn(data, language)
            return result
        value, unit = parse_number(self.find_raw(self.key, data, language))
        if value is None:
            return None
        return _to_kwh(value, unit) if self.energy else value


@dataclass(frozen=True, kw_only=True)
class IsgBinarySensorDescription(BinarySensorEntityDescription, IsgValueMixin):
    """An on/off item of a status page.

    Status pages only list the items that are currently on, so an item that is
    missing from a page that was read is off. If none of the pages was read,
    the state is unknown.
    """

    # create the entity once the item is known, not only once it was on
    always_create: bool = False
    # create it from the start if this holds for the values that were read
    # and the label is known in the language of the ISG; otherwise once on
    create_when: Callable[[dict[str, Any]], bool] | None = None
    value_fn: ValueFn | None = None

    def extract(self, data: dict[str, PageTables], language: str | None) -> bool | None:
        """Return the state, or None if no status page was read."""
        if not any(page in data for page in self.pages):
            return None
        if self.value_fn is not None:
            state: bool | None = self.value_fn(data, language)
            return state
        return self.find_raw(self.key, data, language) is True


_INFO = (PAGE_INFO_HEATPUMP,)
_SYS = (PAGE_INFO_SYSTEM,)
_ANA = (PAGE_DIAGNOSIS_ANALYSIS,)
_HP_STATUS = (PAGE_DIAGNOSIS_HEAT_PUMP_STATUS,)
_STATUS = (PAGE_DIAGNOSIS_HEAT_PUMP_STATUS, PAGE_DIAGNOSIS_SYSTEM_STATUS)
_BAL = (PAGE_ENERGY_BALANCE,)
_VER = (PAGE_DIAGNOSIS_SYSTEM,)
_MSG = (PAGE_MESSAGES,)
_DIAG = {"entity_category": EntityCategory.DIAGNOSTIC}
_EXPERT = {
    "entity_category": EntityCategory.DIAGNOSTIC,
    "entity_registry_enabled_default": False,
}

_TEMP = {
    "native_unit_of_measurement": UnitOfTemperature.CELSIUS,
    "device_class": SensorDeviceClass.TEMPERATURE,
    "state_class": SensorStateClass.MEASUREMENT,
    "suggested_display_precision": 1,
}
_PRESSURE = {
    "native_unit_of_measurement": UnitOfPressure.BAR,
    "device_class": SensorDeviceClass.PRESSURE,
    "state_class": SensorStateClass.MEASUREMENT,
    "suggested_display_precision": 2,
}
_FREQ = {
    "native_unit_of_measurement": UnitOfFrequency.HERTZ,
    "device_class": SensorDeviceClass.FREQUENCY,
    "state_class": SensorStateClass.MEASUREMENT,
    "suggested_display_precision": 0,
}
_PCT = {
    "native_unit_of_measurement": PERCENTAGE,
    "state_class": SensorStateClass.MEASUREMENT,
    "suggested_display_precision": 0,
}
_FLOW = {
    "native_unit_of_measurement": UnitOfVolumeFlowRate.LITERS_PER_MINUTE,
    "device_class": SensorDeviceClass.VOLUME_FLOW_RATE,
    "state_class": SensorStateClass.MEASUREMENT,
    "suggested_display_precision": 1,
}
_HOURS = {
    "native_unit_of_measurement": UnitOfTime.HOURS,
    "device_class": SensorDeviceClass.DURATION,
    "state_class": SensorStateClass.TOTAL_INCREASING,
    "suggested_display_precision": 0,
}
_MINUTES = {
    "native_unit_of_measurement": UnitOfTime.MINUTES,
    "device_class": SensorDeviceClass.DURATION,
    "state_class": SensorStateClass.MEASUREMENT,
    "suggested_display_precision": 0,
}
_COUNT = {
    "state_class": SensorStateClass.TOTAL_INCREASING,
    "suggested_display_precision": 0,
}
_ENERGY = {
    "native_unit_of_measurement": UnitOfEnergy.KILO_WATT_HOUR,
    "device_class": SensorDeviceClass.ENERGY,
    "state_class": SensorStateClass.TOTAL_INCREASING,
    "suggested_display_precision": 1,
    "energy": True,
}
# rolling sums of the energy balance: neither total nor increasing
_BALANCE_ENERGY = {
    "native_unit_of_measurement": UnitOfEnergy.KILO_WATT_HOUR,
    "state_class": SensorStateClass.MEASUREMENT,
    "suggested_display_precision": 1,
    "energy": True,
}
_BALANCE_EFFICIENCY = {
    "state_class": SensorStateClass.MEASUREMENT,
    "suggested_display_precision": 2,
}
_KELVIN_DIFF = {
    "native_unit_of_measurement": UnitOfTemperature.KELVIN,
    "state_class": SensorStateClass.MEASUREMENT,
    "suggested_display_precision": 1,
}
_CURRENT = {
    "native_unit_of_measurement": UnitOfElectricCurrent.AMPERE,
    "device_class": SensorDeviceClass.CURRENT,
    "state_class": SensorStateClass.MEASUREMENT,
    "suggested_display_precision": 1,
}


def _s(key: str, pages: tuple[str, ...], **kwargs: Any) -> IsgSensorDescription:
    return IsgSensorDescription(
        key=key, translation_key=f"http_{key}", pages=pages, **kwargs
    )


def _b(key: str, pages: tuple[str, ...], **kwargs: Any) -> IsgBinarySensorDescription:
    kwargs.setdefault("device_class", BinarySensorDeviceClass.RUNNING)
    return IsgBinarySensorDescription(
        key=key, translation_key=f"http_{key}", pages=pages, **kwargs
    )


# --- values that are not a single labelled row ------------------------------
_STATUS_PAGES = (PAGE_DIAGNOSIS_SYSTEM_STATUS, PAGE_DIAGNOSIS_HEAT_PUMP_STATUS)
NO_STATUS = "-"


# abbreviations kept in capitals in the active status text
_STATUS_ABBREVIATIONS = {
    "CAN",
    "DHW",
    "ECS",
    "EVU",
    "HK",
    "NHZ",
    "PAC",
    "SG",
    "WP",
    "ZE",
}
_WORD_RE = re.compile(r"[^\W\d_]+")


def _status_name(label: str) -> str:
    """Status item as text: "HEIZKREIS 1 PUMPE" -> "Heizkreis 1 Pumpe".

    The ISG prints the items in capitals; every word starts with a capital
    (German nouns), abbreviations stay in capitals.
    """
    return _WORD_RE.sub(
        lambda word: (
            word[0]
            if word[0] in _STATUS_ABBREVIATIONS
            else word[0][0] + word[0][1:].lower()
        ),
        label,
    )


def _active_status(data: dict[str, PageTables], _language: str | None) -> str | None:
    """List every item the status pages show as on, e.g. "Heizen, Verdichter".

    Covers items without an entity of their own (summer mode, DHW, utility
    lock, ...), in the language of the ISG.
    """
    if not any(page in data for page in _STATUS_PAGES):
        return None
    items: list[str] = []
    for page in _STATUS_PAGES:
        for rows in data.get(page, {}).values():
            for label, value in rows.items():
                name = _status_name(label)
                if value is True and name not in items:
                    items.append(name)
    return ", ".join(items)[:255] if items else NO_STATUS


def _energy_management_rows(
    data: dict[str, PageTables], language: str | None
) -> dict[str, str | bool]:
    labels = candidates(TABLE_LABELS["energy_management"], language)
    for heading, rows in data.get(PAGE_INFO_SYSTEM, {}).items():
        if heading in labels:
            return rows
    return {}


# what the energy management table shows while SG Ready is switched off
_SG_READY_OFF = {"DEAKTIVIERT", "DISABLED", "DÉSACTIVÉ", "DESACTIVE", "GEDEACTIVEERD"}


def _sg_ready(data: dict[str, PageTables], language: str | None) -> bool | None:
    """SG Ready switched on.

    The energy management table marks its state with an "on" icon next to
    a label, "Deaktiviert" while SG Ready is off.
    """
    rows = _energy_management_rows(data, language)
    states = [label for label, value in rows.items() if value is True]
    if not states:
        return None
    return all(label.upper() not in _SG_READY_OFF for label in states)


def _sg_ready_input(number: int) -> ValueFn:
    def _value(data: dict[str, PageTables], language: str | None) -> bool | None:
        raw = _energy_management_rows(data, language).get(f"SG READY {number}")
        return None if raw is None else str(raw).strip() == "1"

    return _value


_VERSION_ROWS = 2  # software number and its revision


def component_versions(tables: PageTables) -> dict[str, str]:
    """Return the software of the components on Diagnosis > System.

    Tables in order: controller (WPM), heat pump, FES, FET 1..n, ISG, CAN
    status. Headings are translated except FES/FET/ISG, so controller and
    heat pump are taken by position. Each has the software number and its
    revision in its first two rows, e.g. ``{"controller": "449.11"}``.
    """
    result: dict[str, str] = {}
    fet: list[str] = []
    for heading, rows in tables.items():
        values = [str(value) for value in rows.values() if isinstance(value, str)]
        if (
            heading == "ISG"
            or len(values) < _VERSION_ROWS
            or not (values[0].isdigit() and values[1].isdigit())
        ):
            continue
        version = f"{values[0]}.{values[1]}"
        if heading == "FES":
            result["fes"] = version
        elif heading.startswith("FET"):
            fet.append(version if heading == "FET 1" else f"{heading}: {version}")
        elif "controller" not in result:
            result["controller"] = version
        elif "heat_pump" not in result:
            result["heat_pump"] = version
    if fet:
        result["fet"] = ", ".join(fet)
    return result


def _can_status(data: dict[str, PageTables], _language: str | None) -> bool | None:
    """CAN bus to the heat pump manager.

    Its table ("CAN Status", "CAN-Status") has one row whose label is the
    state ("OK", "STÖRUNG", ...); the icon next to it is the same in both
    cases, so only "OK" counts.
    """
    for heading, rows in data.get(PAGE_DIAGNOSIS_SYSTEM, {}).items():
        if "CAN" not in heading:
            continue
        for label, value in rows.items():
            if isinstance(value, bool):
                return label == "OK"
    return None


def _message(field: str, *, number: bool = False) -> ValueFn:
    def _value(data: dict[str, PageTables], _language: str | None) -> Any:
        raw = data.get(PAGE_MESSAGES, {}).get(MESSAGES_TABLE, {}).get(field)
        if raw is None or not number:
            return raw
        return float(raw)

    return _value


def _last_message(data: dict[str, PageTables], language: str | None) -> str | None:
    """Latest entry of the message list, e.g. ``08.12.2026 13:22 - 30094: Wichtige ...``.

    The ISG gives only the number; its text is known in German only, so
    other languages show the number.
    """
    entry = data.get(PAGE_MESSAGES, {}).get(MESSAGES_TABLE, {})
    code = entry.get("CODE")
    if not isinstance(code, str) or not code:
        return None
    text = MESSAGE_TEXTS_DE.get(code) if language == DE else None
    message = f"{code}: {text}" if text else code
    return f"{entry['TIME']} - {message}" if entry.get("TIME") else message


SENSOR_DESCRIPTIONS: tuple[IsgSensorDescription, ...] = (
    # --- INFO > SYSTEM ------------------------------------------------------
    _s(ROOM_TEMPERATURE_KEY, _SYS, **_TEMP),
    _s(
        ROOM_HUMIDITY_KEY,
        _SYS,
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.HUMIDITY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
    ),
    _s(OUTSIDE_TEMPERATURE_KEY, _SYS, **_TEMP),
    _s(DHW_TEMPERATURE_KEY, _SYS, table="dhw", **_TEMP),
    _s(TARGET_DHW_TEMPERATURE_KEY, _SYS, table="dhw", **_TEMP),
    _s(FLOW_TEMPERATURE_KEY, _SYS, **_TEMP),
    _s(TARGET_FLOW_TEMPERATURE_KEY, _SYS, **_TEMP),
    _s("hp_flow_temperature_actual", _SYS, **_TEMP),
    _s("booster_flow_temperature_actual", _SYS, **_TEMP),
    _s("return_temperature_actual", _SYS, **_TEMP),
    _s("buffer_temperature", _SYS, **_TEMP),
    _s("target_buffer_temperature", _SYS, **_TEMP),
    _s("heating_pressure", _SYS, **_PRESSURE),
    _s("heating_volume_flow", _SYS, table="heating", **_FLOW),
    _s("target_room_temperature", _SYS, **_TEMP),
    _s("dew_point_temperature", _SYS, **_TEMP, **_EXPERT),
    _s("source_temperature", _SYS, table="source", **_TEMP),
    # --- INFO > HEAT PUMP > PROCESS DATA -----------------------------------
    _s("compressor_speed_actual", _INFO, **_FREQ),
    _s("compressor_speed_target", _INFO, **_FREQ),
    _s("source_flow_temperature", _INFO, **_TEMP),
    _s("source_return_temperature", _INFO, **_TEMP),
    _s("source_pump_power", _INFO, **_PCT),
    _s("source_pressure", (*_INFO, *_SYS), **_PRESSURE),
    _s("hp_flow_temperature", _INFO, table="process_data", **_TEMP),
    _s("hp_return_temperature", _INFO, table="process_data", **_TEMP),
    _s("evaporator_temperature", _INFO, **_TEMP, **_DIAG),
    _s("evaporator_exhaust_air_temperature", _INFO, **_TEMP),
    _s("evaporator_inlet_temperature", _INFO, **_TEMP),
    _s("compressor_inlet_temperature", _INFO, **_TEMP),
    _s("intermediate_injection_temperature", _INFO, **_TEMP, **_EXPERT),
    _s("hot_gas_temperature", _INFO, **_TEMP),
    _s("condenser_temperature", _INFO, **_TEMP, **_DIAG),
    _s("oil_sump_temperature", _INFO, **_TEMP, **_DIAG),
    _s("expansion_valve_inlet_temperature", _INFO, **_TEMP, **_DIAG),
    _s("low_pressure", _INFO, **_PRESSURE, **_DIAG),
    _s("medium_pressure", _INFO, **_PRESSURE),
    _s("high_pressure", _INFO, **_PRESSURE, **_DIAG),
    _s("hp_volume_flow", _INFO, **_FLOW),
    _s("inverter_current", _INFO, **_CURRENT, **_DIAG),
    _s(
        "inverter_voltage",
        _INFO,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        **_DIAG,
    ),
    _s(
        "inverter_power",
        _INFO,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    _s("fan_power", _INFO, **_PCT),
    # --- INFO > HEAT PUMP > AMOUNT OF HEAT / POWER CONSUMPTION --------------
    _s(HEATING_KEY, _INFO, table="amount_of_heat", **_ENERGY),
    # total counters keep the state class they were released with
    _s(
        TOTAL_HEATING_KEY,
        _INFO,
        table="amount_of_heat",
        **{**_ENERGY, "state_class": SensorStateClass.TOTAL},
    ),
    _s("dhw_heating_energy", _INFO, table="amount_of_heat", **_ENERGY),
    _s("total_dhw_heating_energy", _INFO, table="amount_of_heat", **_ENERGY),
    _s("total_booster_heating_energy", _INFO, table="amount_of_heat", **_ENERGY),
    _s("total_booster_dhw_energy", _INFO, table="amount_of_heat", **_ENERGY),
    _s(POWER_CONSUMPTION_KEY, _INFO, table="power_consumption", **_ENERGY),
    _s(POWER_CONSUMPTION_DHW_KEY, _INFO, table="power_consumption", **_ENERGY),
    _s(
        TOTAL_POWER_CONSUMPTION_KEY,
        _INFO,
        table="power_consumption",
        **{**_ENERGY, "state_class": SensorStateClass.TOTAL},
    ),
    _s(
        TOTAL_POWER_CONSUMPTION_DHW_KEY,
        _INFO,
        table="power_consumption",
        **{**_ENERGY, "state_class": SensorStateClass.TOTAL},
    ),
    # --- INFO > HEAT PUMP > RUNTIME / STARTS --------------------------------
    _s(COMPRESSOR_STARTS_KEY, _INFO, table="starts", **_COUNT),
    _s("runtime_heating", _INFO, table="runtime", **_HOURS),
    _s("runtime_dhw", _INFO, table="runtime", **_HOURS),
    _s("runtime_defrost", _INFO, table="runtime", **_HOURS),
    _s("runtime_booster_1", _INFO, table="runtime", **_HOURS, **_DIAG),
    _s("runtime_booster_2", _INFO, table="runtime", **_HOURS, **_DIAG),
    _s("runtime_booster_1_2", _INFO, table="runtime", **_HOURS, **_DIAG),
    _s("runtime_passive_cooling", _INFO, table="runtime", **_HOURS),
    _s("defrost_starts", _INFO, table="runtime", **_COUNT),
    _s("defrost_duration", _INFO, table="runtime", **_MINUTES, **_DIAG),
    # --- DIAGNOSIS ----------------------------------------------------------
    _s("remaining_standstill", _STATUS, **_MINUTES, **_DIAG),
    _s("superheat_target", _ANA, **_KELVIN_DIFF, **_EXPERT),
    _s("superheat_actual", _ANA, **_KELVIN_DIFF, **_EXPERT),
    _s("exv_opening", _ANA, **_PCT, **_EXPERT),
    # intermediate injection (ZE, vapour injection) of e.g. WPL 25
    _s("superheat_ze_target", _ANA, **_KELVIN_DIFF, **_EXPERT),
    _s("superheat_ze_actual", _ANA, **_KELVIN_DIFF, **_EXPERT),
    _s("exv_ze_opening", _ANA, **_PCT, **_EXPERT),
    _s("subcooling_condenser", _ANA, **_KELVIN_DIFF, **_EXPERT),
    _s("inverter_ambient_temperature", _ANA, **_TEMP, **_EXPERT),
    _s("inverter_compressor_temperature", _ANA, **_TEMP, **_EXPERT),
    _s("compressor_motor_current", _ANA, **_CURRENT, **_EXPERT),
    _s(
        "compressor_speed_limit",
        _ANA,
        state_class=SensorStateClass.MEASUREMENT,
        **_EXPERT,
    ),
    # --- INFO > ENERGY BALANCE (rolling sums, read every few minutes) -------
    *(
        _s(
            f"{kind}_{use}_{period}",
            _BAL,
            table=table,
            **(_BALANCE_EFFICIENCY if kind == "efficiency" else _BALANCE_ENERGY),
            **(
                {}
                if period != "prev_12m"
                else {"entity_registry_enabled_default": False}
            ),
        )
        for kind, table in (
            ("heat", "amount_of_heat"),
            ("consumption", "balance_consumption"),
            ("efficiency", "balance_efficiency"),
        )
        for use in ("heating", "dhw")
        for period in ("24h", "12m", "prev_12m")
    ),
    # --- STATUS, ENERGY MANAGEMENT ------------------------------------------
    _s("active_status", _STATUS_PAGES, value_fn=_active_status),
    # --- DIAGNOSIS > SYSTEM, MESSAGE LIST (read every few minutes) ----------
    _s("last_message", _MSG, value_fn=_last_message, **_DIAG),
    _s(
        "message_count",
        _MSG,
        value_fn=_message("COUNT", number=True),
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        **_DIAG,
    ),
)


def _always(_values: dict[str, Any]) -> bool:
    return True


def _has(*keys: str) -> Callable[[dict[str, Any]], bool]:
    """Create the entity if the system shows one of these values."""
    return lambda values: any(key in values for key in keys)


BINARY_SENSOR_DESCRIPTIONS: tuple[IsgBinarySensorDescription, ...] = (
    # WPM 3i lists it on the system status page only
    _b(COMPRESSOR_STATUS_KEY, _STATUS_PAGES, create_when=_always),
    _b(AUXILIARY_HEATER_STATUS_KEY, _HP_STATUS, table="heat_pump_status"),
    _b(BOOSTER_HEATER_1_STATUS_KEY, _HP_STATUS, table="heat_pump_status"),
    _b(BOOSTER_HEATER_2_STATUS_KEY, _HP_STATUS, table="heat_pump_status"),
    # operating status ("ABTAUEN") and heat pump status ("DEGIVRAGE",
    # "ONTDOOIEN" on French and Dutch ISG connect pages)
    _b(
        DEFROST_STATUS_KEY,
        _STATUS_PAGES,
        # air source heat pumps count their defrosts
        create_when=_has("runtime_defrost", "defrost_starts"),
    ),
    # status page items, created once seen on (like the ones above)
    _b(
        "heating_mode",
        (PAGE_DIAGNOSIS_SYSTEM_STATUS,),
        table="operating_status",
        create_when=_always,
    ),
    _b("heating_circuit_1_pump", _STATUS_PAGES, create_when=_always),
    _b("buffer_charging_pump_1", _STATUS_PAGES),
    _b("dhw_mode", _STATUS_PAGES, create_when=_has(DHW_TEMPERATURE_KEY)),
    _b("dhw_charging_pump", _STATUS_PAGES),
    _b(
        "dhw_valve",
        _STATUS_PAGES,
        device_class=BinarySensorDeviceClass.OPENING,
        **_DIAG,
    ),
    _b("source_pump", _STATUS_PAGES),
    _b("oil_sump_heater", _HP_STATUS, **_DIAG),
    # a fault of the heat pump; not reported by the Modbus registers
    _b(
        "fault",
        _STATUS_PAGES,
        device_class=BinarySensorDeviceClass.PROBLEM,
        create_when=_always,
    ),
    _b("reversing_valve", _HP_STATUS, device_class=None, **_DIAG),
    _b(
        "inverter_power_supply",
        _HP_STATUS,
        device_class=BinarySensorDeviceClass.POWER,
        **_DIAG,
    ),
    _b(
        # "PASSIVKÜHLVENTIL HEIZEN": the valve of the passive cooling stands
        # in its heating position; it says nothing about an open valve
        "passive_cooling_valve",
        _HP_STATUS,
        device_class=None,
    ),
    # always shown once their page is read
    # key of the former text sensor, so that its entity is migrated
    _b(
        "sg_ready_state",
        _SYS,
        value_fn=_sg_ready,
        device_class=None,
        always_create=True,
    ),
    _b("sg_ready_input_1", _SYS, value_fn=_sg_ready_input(1), always_create=True),
    _b("sg_ready_input_2", _SYS, value_fn=_sg_ready_input(2), always_create=True),
    _b(
        "can_status",
        _VER,
        value_fn=_can_status,
        always_create=True,
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        **_DIAG,
    ),
)

ALL_DESCRIPTIONS: tuple[IsgSensorDescription | IsgBinarySensorDescription, ...] = (
    *SENSOR_DESCRIPTIONS,
    *BINARY_SENSOR_DESCRIPTIONS,
)


def extract_values(
    data: dict[str, PageTables], language: str | None = None
) -> dict[str, Any]:
    """Resolve the catalog against the parsed pages.

    Only values the ISG currently shows are returned; absent rows are not part
    of the result (the entity then reports "unknown"). ``CREATE_KEYS_KEY``
    names the status items whose entities are created before they were on.
    """
    result: dict[str, Any] = {}
    for description in ALL_DESCRIPTIONS:
        value = description.extract(data, language)
        if value is not None:
            result[description.key] = value
    result[CREATE_KEYS_KEY] = sorted(
        description.key
        for description in BINARY_SENSOR_DESCRIPTIONS
        if description.key in result
        and description.create_when is not None
        and language in ROW_LABELS.get(description.key, {})
        and description.create_when(result)
    )
    return result


_HW_LABELS = (
    ("controller", "WPM"),
    ("heat_pump", "WP"),
    ("fes", "FES"),
    ("fet", "FET"),
)


def extract_hardware_version(tables: PageTables) -> str | None:
    """Return the software of the components for the device page.

    E.g. ``WPM 449.11 · WP 445.3 · FES 502.6 · FET 501.3``; a component
    the system does not have is left out.
    """
    versions = component_versions(tables)
    parts = [f"{label} {versions[key]}" for key, label in _HW_LABELS if key in versions]
    return " · ".join(parts) or None


def extract_version(tables: PageTables, language: str | None) -> str | None:
    """Return the ISG software version from the Diagnosis > System page."""
    rows = tables.get("ISG")
    if not rows:
        return None
    parts = []
    for part in ("major", "minor", "revision"):
        labels = candidates(VERSION_LABELS[part], language)
        value = next((rows[lbl.upper()] for lbl in labels if lbl.upper() in rows), None)
        if value is None:
            return None  # e.g. ISG still booting; read again later
        parts.append(str(value))
    return ".".join(parts)


def unknown_labels(data: dict[str, PageTables]) -> dict[str, dict[str, list[str]]]:
    """List row labels not covered by any known label (for diagnostics).

    Helps users of not yet supported ISG languages or models to contribute
    the missing entries of ``isg_labels``.
    """
    known = {
        label
        for labels in ROW_LABELS.values()
        for entries in labels.values()
        for label in entries
    }
    result: dict[str, dict[str, list[str]]] = {}
    for page, tables in data.items():
        for heading, rows in tables.items():
            missing = sorted(label for label in rows if label not in known)
            if missing:
                result.setdefault(page, {})[heading] = missing
    return result
