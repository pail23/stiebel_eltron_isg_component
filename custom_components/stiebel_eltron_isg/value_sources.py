"""Which interface delivers which value: Modbus first, the ISG web interface second.

Every value the web interface (HTTP) shows is listed here under its HTTP key.
If a Modbus entity of the WPM family reads the same quantity, its key is
given: with Modbus available, that Modbus entity provides the value and no
HTTP entity is created for it. Without Modbus (old ISGs, Modbus switched off),
the HTTP entity is created instead.

The pairs were matched by register and page names. ``confirmed=True`` marks
the pairs both sides showed with the same value on a real installation (a
WPE-I with WPMsystem, December 2026); the others still need that check.

Values only Modbus provides (setpoints, operating mode, SG Ready switches,
heat pumps 2-6, heating circuits 2-5, ...) are not listed: they are never read
over HTTP. Control is Modbus only.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class Source(StrEnum):
    """The interface a value was read from, as shown in the diagnostics."""

    MODBUS = "modbus"
    HTTP = "http"


@dataclass(frozen=True)
class ValuePair:
    """A quantity both interfaces read."""

    modbus_key: str
    # The two sides were seen with the same value on a real installation.
    confirmed: bool = False
    note: str = ""
    # The web interface reads this value more precisely: the Modbus entity
    # keeps its id and history but shows the web value while there is one.
    prefer_web: bool = False
    # Other Modbus entities reading the same value on other controllers,
    # e.g. the per heat pump runtimes of a WPMsystem.
    alternatives: tuple[str, ...] = ()

    @property
    def modbus_keys(self) -> tuple[str, ...]:
        """Return every Modbus entity key that reads this value."""
        return (self.modbus_key, *self.alternatives)


# Day counters: Modbus reports whole kWh only (11 kWh), the web interface
# three decimals (11.174 kWh), measured on a WPE-I in December 2026.
# HTTP key -> Modbus entity of the WPM / WPM 3i families reading the same value.
# HTTP keys missing here have no Modbus counterpart and always come from HTTP.
WPM_PAIRS: dict[str, ValuePair] = {
    # --- system values ---------------------------------------------------
    "room_temperature": ValuePair("actual_room_temperature_hk1", confirmed=True),
    "room_relative_humidity": ValuePair("actual_humidity_hk1", confirmed=True),
    "target_room_temperature": ValuePair("target_room_temperature_hk1", confirmed=True),
    "dew_point_temperature": ValuePair("dew_point_temperature_hk1", confirmed=True),
    "outside_temperature": ValuePair("outdoor_temperature", confirmed=True),
    "dhw_temperature": ValuePair("actual_temperature_water", confirmed=True),
    "target_dhw_temperature": ValuePair("target_temperature_water", confirmed=True),
    # Web "ISTTEMPERATUR HK 1" / "SOLLTEMPERATUR HK 1", not the system flow.
    "flow_temperature": ValuePair("actual_temperature_hk1"),
    "target_flow_temperature": ValuePair("target_temperature_hk1", confirmed=True),
    "hp_flow_temperature_actual": ValuePair("flow_temperature_wp", confirmed=True),
    "booster_flow_temperature_actual": ValuePair(
        "flow_temperature_nhz", confirmed=True
    ),
    "return_temperature_actual": ValuePair("return_temperature"),
    "buffer_temperature": ValuePair("actual_temperature_buffer"),
    "target_buffer_temperature": ValuePair("target_temperature_buffer"),
    "heating_pressure": ValuePair("heater_pressure", confirmed=True),
    "heating_volume_flow": ValuePair("volume_stream", confirmed=True),
    "source_temperature": ValuePair("source_temperature"),
    "source_pressure": ValuePair("source_pressure"),
    # --- heat pump 1 process data ----------------------------------------
    "hp_flow_temperature": ValuePair("flow_temperature_wp1", confirmed=True),
    "hp_return_temperature": ValuePair("return_temperature_wp1", confirmed=True),
    "hot_gas_temperature": ValuePair("hot_gas_temperature_wp1", confirmed=True),
    "low_pressure": ValuePair("low_pressure_wp1", confirmed=True),
    "high_pressure": ValuePair("high_pressure_wp1", confirmed=True),
    "hp_volume_flow": ValuePair("volume_stream_wp1", confirmed=True),
    "inverter_power": ValuePair(
        "current_power_consumption", note="Modbus: inverter_power_iws_1"
    ),
    # --- amount of heat / power consumption (day and total) --------------
    "heating_energy": ValuePair("produced_heating_today", prefer_web=True),
    "total_heating_energy": ValuePair("produced_heating_total", confirmed=True),
    "dhw_heating_energy": ValuePair("produced_water_heating_today", prefer_web=True),
    "total_dhw_heating_energy": ValuePair(
        "produced_water_heating_total", confirmed=True
    ),
    "total_booster_heating_energy": ValuePair(
        "produced_electrical_booster_heating_total", confirmed=True
    ),
    "total_booster_dhw_energy": ValuePair(
        "produced_electrical_booster_water_heating_total", confirmed=True
    ),
    "power_consumption": ValuePair("consumed_heating_today", prefer_web=True),
    "power_consumption_dhw": ValuePair("consumed_water_heating_today", prefer_web=True),
    "total_power_consumption": ValuePair("consumed_heating_total", confirmed=True),
    "total_power_consumption_dhw": ValuePair(
        "consumed_water_heating_total", confirmed=True
    ),
    # --- runtimes ---------------------------------------------------------
    "runtime_heating": ValuePair(
        "compressor_heating", alternatives=("compressor_heating_hp_1",)
    ),
    "runtime_dhw": ValuePair(
        "compressor_heating_water", alternatives=("compressor_heating_water_hp_1",)
    ),
    "runtime_passive_cooling": ValuePair(
        "cooling_runtime",
        alternatives=("cooling_runtime_hp_1",),
        note="Modbus 'VD KÜHLEN', passive on brine systems",
    ),
    "runtime_booster_1": ValuePair("nhz_1_runtime"),
    "runtime_booster_2": ValuePair("nhz_2_runtime"),
    "runtime_booster_1_2": ValuePair("nhz_1_2_runtime"),
    # --- energy balance (rolling windows) ---------------------------------
    "heat_heating_24h": ValuePair("produced_heating_last_24h"),
    "heat_heating_12m": ValuePair("produced_heating_12m"),
    "heat_heating_prev_12m": ValuePair("produced_heating_prev_12m"),
    "heat_dhw_24h": ValuePair("produced_water_heating_last_24h"),
    "heat_dhw_12m": ValuePair("produced_water_heating_12m"),
    "heat_dhw_prev_12m": ValuePair("produced_water_heating_prev_12m"),
    "consumption_heating_24h": ValuePair("consumed_heating_last_24h"),
    "consumption_heating_12m": ValuePair("consumed_heating_12m"),
    "consumption_heating_prev_12m": ValuePair("consumed_heating_prev_12m"),
    "consumption_dhw_24h": ValuePair("consumed_water_heating_last_24h"),
    "consumption_dhw_12m": ValuePair("consumed_water_heating_12m"),
    "consumption_dhw_prev_12m": ValuePair("consumed_water_heating_prev_12m"),
    "efficiency_heating_24h": ValuePair("efficiency_heating_1_24_h"),
    "efficiency_heating_12m": ValuePair("efficiency_heating_1_12_m"),
    "efficiency_heating_prev_12m": ValuePair("efficiency_heating_13_24_m"),
    "efficiency_dhw_24h": ValuePair("efficiency_dhw_1_24_h"),
    "efficiency_dhw_12m": ValuePair("efficiency_dhw_1_12_m"),
    "efficiency_dhw_prev_12m": ValuePair("efficiency_dhw_13_24_m"),
    # --- status (binary sensors) ------------------------------------------
    "compressor_status": ValuePair("compressor_on", confirmed=True),
    "defrost_status": ValuePair("evaporator_defrost", confirmed=True),
    "heating_mode": ValuePair("is_heating", confirmed=True),
    "dhw_mode": ValuePair("is_heating_water", confirmed=True),
    "heating_circuit_1_pump": ValuePair("heating_circuit_1_pump"),
    "buffer_charging_pump_1": ValuePair("buffer_1_charging_pump", confirmed=True),
    "dhw_charging_pump": ValuePair("dhw_charging_pump", confirmed=True),
    "source_pump": ValuePair("source_pump", confirmed=True),
    "booster_heater_1_status": ValuePair("emergency_heating_1", confirmed=True),
    "booster_heater_2_status": ValuePair("emergency_heating_2", confirmed=True),
    "fault": ValuePair("error_status", confirmed=True),
    # --- energy management --------------------------------------------------
    "sg_ready_state": ValuePair("sg_ready_state"),
    "sg_ready_input_1": ValuePair(
        "sg_ready_input_1", note="Modbus: a switch, HTTP: a binary sensor"
    ),
    "sg_ready_input_2": ValuePair(
        "sg_ready_input_2", note="Modbus: a switch, HTTP: a binary sensor"
    ),
}


# HTTP key -> Modbus entity of the LWZ family (LWZ, THZ, LWZ x04 SOL).
LWZ_PAIRS: dict[str, ValuePair] = {
    "room_temperature": ValuePair("actual_room_temperature_hk1"),
    "target_room_temperature": ValuePair("target_room_temperature_hk1"),
    "room_relative_humidity": ValuePair("actual_humidity"),
    "dew_point_temperature": ValuePair("dew_point_temperature_hk1"),
    "outside_temperature": ValuePair("outdoor_temperature"),
    "flow_temperature": ValuePair("flow_temperature"),
    "return_temperature_actual": ValuePair("return_temperature"),
    "heating_volume_flow": ValuePair("volume_stream"),
    "heating_pressure": ValuePair("heater_pressure"),
    "dhw_temperature": ValuePair("actual_temperature_water"),
    "target_dhw_temperature": ValuePair("target_temperature_water"),
    "hot_gas_temperature": ValuePair("hot_gas_temperature"),
    "high_pressure": ValuePair("high_pressure"),
    "low_pressure": ValuePair("low_pressure"),
    "compressor_starts": ValuePair("compressor_starts"),
    "compressor_speed_actual": ValuePair("compressor_speed"),
    "runtime_heating": ValuePair("compressor_heating"),
    "runtime_dhw": ValuePair("compressor_heating_water"),
    **{
        key: WPM_PAIRS[key]
        for key in (
            "heating_energy",
            "total_heating_energy",
            "dhw_heating_energy",
            "total_dhw_heating_energy",
            "total_booster_heating_energy",
            "total_booster_dhw_energy",
            "power_consumption",
            "power_consumption_dhw",
            "total_power_consumption",
            "total_power_consumption_dhw",
            "sg_ready_state",
        )
    },
    "compressor_status": ValuePair("compressor_on"),
    "defrost_status": ValuePair("evaporator_defrost"),
    "heating_mode": ValuePair("is_heating"),
    "dhw_mode": ValuePair("is_heating_water"),
    "fault": ValuePair("error_status"),
}

# Modbus register family (``ControllerFamily`` value) -> the pairs it covers.
PAIRS_BY_FAMILY: dict[str, dict[str, ValuePair]] = {
    "wpm": WPM_PAIRS,
    "wpm_3i": WPM_PAIRS,
    "lwz": LWZ_PAIRS,
}


# Modbus keys whose entity shows the web value while the web interface is read.
WEB_PREFERRED_MODBUS_KEYS: dict[str, str] = {
    pair.modbus_key: http_key
    for pairs in (WPM_PAIRS, LWZ_PAIRS)
    for http_key, pair in pairs.items()
    if pair.prefer_web
}


def modbus_pair(http_key: str, modbus_family: str | None) -> ValuePair | None:
    """Return the Modbus entity reading the same value, None if there is none."""
    if modbus_family is None:
        return None
    return PAIRS_BY_FAMILY.get(modbus_family, {}).get(http_key)


def web_shown_modbus_keys(
    web_data: Mapping[str, Any] | None, modbus_family: str | None
) -> frozenset[str] | None:
    """Return the Modbus keys whose value the web interface shows.

    None when the web interface was not read, so nothing can be judged.
    """
    if not web_data or modbus_family is None:
        return None
    pairs = PAIRS_BY_FAMILY.get(modbus_family)
    if not pairs:
        return None
    return frozenset(
        modbus_key
        for http_key, pair in pairs.items()
        if web_data.get(http_key) is not None
        for modbus_key in pair.modbus_keys
    )
