"""Diagnostics support for Stiebel Eltron ISG.

Besides the raw values of both interfaces, the diagnostics show for every
entity which interface it is read from (``value_sources``), and for every
value both interfaces read, what each of them reported (``value_pairs``).
The second list is how the Modbus/web pairs in ``value_sources.py`` are
confirmed on a real installation.
"""

from __future__ import annotations

import re
from typing import Any, Final

from homeassistant.components.diagnostics.util import async_redact_data
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntry

from .coordinator import CONTROLLER_FAMILIES, StiebelEltronConfigEntry
from .entity import build_unique_id
from .http.const import MAC_ADDRESS_KEY
from .http.isg_labels import SUPPORTED_LANGUAGES
from .http.isg_values import ALL_DESCRIPTIONS, unknown_labels
from .http.platform import http_unique_id, modbus_family, paired_modbus_entities
from .value_sources import WEB_PREFERRED_MODBUS_KEYS, Source, modbus_pair

CONFIG_FIELDS_TO_REDACT: Final[set[str]] = {CONF_HOST, CONF_USERNAME, CONF_PASSWORD}
# async_redact_data also converts ConfigEntry.options from MappingProxyType to
# a plain JSON-safe dict, even while there are no sensitive option fields.
OPTIONS_FIELDS_TO_REDACT: Final[set[str]] = set()
# Audited against pystiebeleltron 0.9.0 to 0.11.0:
# the 706 Modbus fields keep the names and addresses of 0.8.0, only the HK3
# pair moved to another component; 0.9.3 adds the WPM ventilation fields
# (air temperatures, humidity, airflow, stages), 0.11.0 the actual and set
# temperatures of HK4 and HK5. None holds a serial, MAC, host or IP;
# controller_identification is the model code. Re-audit this set on dependency
# updates; the web interface shows a MAC address and serial number, which
# ``_scrub`` removes.
DATA_FIELDS_TO_REDACT: Final[set[str]] = set()

# The manufacturer can identify an installation by its MAC address, serial
# number or heat pump id (Diagnosis > System), so those never leave Home
# Assistant, wherever they appear.
WEB_FIELDS_TO_REDACT: Final[set[str]] = {
    MAC_ADDRESS_KEY,
    "serial",
    "serial_number",
    "HP-ID",
}
_MAC_RE = re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b")
# Word stems of "serial number" in the twelve ISG languages (SERIE: DE, NL, SV,
# DA, IT, ES; SERIAL: EN; SÉRIE: FR; SERYJ: PL; SÉRIOV: CS; SOROZAT: HU;
# SARJA: FI). A row whose label contains one is dropped, whatever the page.
_SERIAL_LABEL_RE = re.compile(
    r"SERIE|SERIAL|SÉRIE|SERYJ|SÉRIOV|SOROZAT|SARJA", re.IGNORECASE
)
REDACTED = "**REDACTED**"


def _scrub(value: Any) -> Any:
    """Remove MAC addresses and serial-number rows from any nested value."""
    if isinstance(value, dict):
        return {
            key: REDACTED
            if isinstance(key, str)
            and (_SERIAL_LABEL_RE.search(key) or key in WEB_FIELDS_TO_REDACT)
            else _scrub(item)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [_scrub(item) for item in value]
    if isinstance(value, str):
        return _MAC_RE.sub(REDACTED, value)
    return value


def _state_of(hass: HomeAssistant, entity_id: str | None) -> str | None:
    """Return an entity's state, None if it has none."""
    if entity_id is None or (state := hass.states.get(entity_id)) is None:
        return None
    return state.state


def _value_sources(
    hass: HomeAssistant, entry: StiebelEltronConfigEntry
) -> dict[str, dict[str, Any]]:
    """Return, per entity of the entry, the interface it is read from."""
    http_prefix = http_unique_id(entry.entry_id, "")
    modbus_prefix = build_unique_id(entry, "")
    sources: dict[str, dict[str, Any]] = {}
    for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        if entity.unique_id.startswith(http_prefix):
            source, key = Source.HTTP, entity.unique_id.removeprefix(http_prefix)
        else:
            key = entity.unique_id.removeprefix(modbus_prefix)
            # A Modbus entity that shows the more precise web value.
            source = (
                Source.HTTP
                if key in WEB_PREFERRED_MODBUS_KEYS and entry.runtime_data.http
                else Source.MODBUS
            )
        sources[entity.entity_id] = {
            "source": source.value,
            "key": key,
            "state": _state_of(hass, entity.entity_id),
            "disabled": entity.disabled_by is not None,
        }
    return dict(sorted(sources.items()))


def _value_pairs(
    hass: HomeAssistant, entry: StiebelEltronConfigEntry
) -> dict[str, dict[str, Any]]:
    """Return what both interfaces report for each value they share."""
    runtime = entry.runtime_data
    if runtime.http is None or runtime.modbus is None:
        return {}
    family = modbus_family(entry)
    web_data = runtime.http.coordinator.data or {}
    pairs: dict[str, dict[str, Any]] = {}
    for description in ALL_DESCRIPTIONS:
        if (pair := modbus_pair(description.key, family)) is None:
            continue
        found = paired_modbus_entities(hass, entry, pair)
        modbus_key, entity_id = found[0] if found else (pair.modbus_key, None)
        pairs[description.key] = {
            "web_value": web_data.get(description.key),
            "modbus_key": modbus_key,
            "modbus_entity": entity_id,
            "modbus_state": _state_of(hass, entity_id),
            "confirmed": pair.confirmed,
        }
    return pairs


def _modbus_diagnostics(entry: StiebelEltronConfigEntry) -> dict[str, Any] | None:
    """Return the Modbus part, None if the entry reads no Modbus right now."""
    coordinator = entry.runtime_data.modbus
    if coordinator is None:
        return None
    family = CONTROLLER_FAMILIES.get(coordinator.model)
    return {
        "model": coordinator.model.name,
        "model_id": coordinator.model.value,
        "family": None if family is None else family.value,
        "last_update_success": coordinator.last_update_success,
        "data": async_redact_data(coordinator.get_raw_data(), DATA_FIELDS_TO_REDACT),
    }


def _http_diagnostics(entry: StiebelEltronConfigEntry) -> dict[str, Any] | None:
    """Return the web interface part, None if it is not read."""
    http = entry.runtime_data.http
    if http is None:
        return None
    client = http.client
    tables = client.last_tables
    return {
        "last_update_success": http.coordinator.last_update_success,
        "language": client.language,
        "language_supported": client.language in SUPPORTED_LANGUAGES,
        "pages": client.pages,
        "unknown_labels": unknown_labels(tables),
        "device": http.coordinator.device_data,
        "tables": tables,
        "data": http.coordinator.data,
    }


def _diagnostics_for_entry(
    hass: HomeAssistant,
    entry: StiebelEltronConfigEntry,
) -> dict[str, Any]:
    """Build diagnostics shared by the config entry and device endpoints."""
    scrubbed: dict[str, Any] = _scrub({
        "config_entry": async_redact_data(entry.data, CONFIG_FIELDS_TO_REDACT),
        "options": async_redact_data(entry.options, OPTIONS_FIELDS_TO_REDACT),
        "value_sources": _value_sources(hass, entry),
        "value_pairs": _value_pairs(hass, entry),
        "modbus": _modbus_diagnostics(entry),
        "http": _http_diagnostics(entry),
        "register_scan": entry.runtime_data.register_scan,
    })
    return scrubbed


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,
    entry: StiebelEltronConfigEntry,
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    return _diagnostics_for_entry(hass, entry)


async def async_get_device_diagnostics(
    hass: HomeAssistant,
    config_entry: StiebelEltronConfigEntry,
    device: DeviceEntry,
) -> dict[str, Any]:
    """Return entry-scoped diagnostics for its single controller device."""
    return _diagnostics_for_entry(hass, config_entry)
