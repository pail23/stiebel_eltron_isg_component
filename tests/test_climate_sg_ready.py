"""Climate targets follow SG Ready in states 3 and 4, and target changes are refused there."""

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from modbus_connection.mock import MockModbusConnection, WriteEvent
from pystiebeleltron import UNAVAILABLE, ControllerModel
from pystiebeleltron.wpm import (
    WPM_HOLDING_RANGES,
    WPM_INPUT_RANGES,
    WpmStiebelEltronAPI,
)
import pytest

from custom_components.stiebel_eltron_isg.climate import (
    CLIMATE_HK_1,
    CLIMATE_HK_2,
    CLIMATE_HK_3,
    LWZ_CLIMATE_TYPES,
    WPM_3I_CLIMATE_TYPES,
    WPM_CLIMATE_TYPES,
    WPMSYSTEM_CLIMATE_TYPES,
    StiebelEltronWPMClimateEntity,
)
from custom_components.stiebel_eltron_isg.const import DOMAIN, UNIT_ID
from custom_components.stiebel_eltron_isg.entity import build_unique_id

SG_READY_STATE = 5000
OPERATING_MODE = 1500
COMFORT_HK_2 = 1504
COMFORT_HK_3 = 1550
ECO_HK_3 = 1551
LOAD_TEMPERATURE_HC1 = 4253
LOAD_TEMPERATURE_HC2 = 4254
LOAD_TEMPERATURE_HC1_2 = 4271
LOAD_TEMPERATURE_HC2_2 = 4272
LOAD_TEMPERATURE_HC3 = 4273
# Room targets the controller reports, input registers (0-based like the library)
ROOM_TARGET = {CLIMATE_HK_1: 584, CLIMATE_HK_2: 588, CLIMATE_HK_3: 592}


async def _setup_wpmsystem(hass, mock_config_entry, mock_get_controller_model, unit):
    """Set up a WPMsystem on the real API over the mock connection."""
    raw = {
        "input": {
            address: 0
            for start, end in WPM_INPUT_RANGES
            for address in range(start, end + 1)
        },
        "holding": {
            address: 0
            for start, end in WPM_HOLDING_RANGES
            for address in range(start, end + 1)
        },
    }
    raw["input"][SG_READY_STATE] = 2
    raw["holding"].update({
        OPERATING_MODE: 2,  # program mode
        1501: 240,  # comfort / eco HK 1
        1502: 200,
        1504: 160,  # comfort / eco HK 2
        1505: 140,
        1550: 170,  # comfort / eco HK 3
        1551: 150,
        LOAD_TEMPERATURE_HC1: 450,
        LOAD_TEMPERATURE_HC2: 225,
        LOAD_TEMPERATURE_HC1_2: 500,
        LOAD_TEMPERATURE_HC2_2: 235,
        LOAD_TEMPERATURE_HC3: 225,
    })
    # Like the WPMsystem this was observed on: no room target reported for HC 1.
    raw["input"].update({
        ROOM_TARGET[CLIMATE_HK_1]: UNAVAILABLE,
        ROOM_TARGET[CLIMATE_HK_2]: 160,
        ROOM_TARGET[CLIMATE_HK_3]: 170,
    })
    unit.load_raw(raw)
    api = WpmStiebelEltronAPI(unit)
    mock_get_controller_model.return_value = ControllerModel.WPMsystem
    mock_config_entry.add_to_hass(hass)
    with patch(
        "custom_components.stiebel_eltron_isg.coordinator.WpmStiebelEltronAPI",
        return_value=api,
    ):
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    registry = er.async_get(hass)
    return {
        key: registry.async_get_entity_id(
            "climate", DOMAIN, build_unique_id(mock_config_entry, key)
        )
        for key in (CLIMATE_HK_1, CLIMATE_HK_2, CLIMATE_HK_3)
    }


def _targets(hass: HomeAssistant, entity_ids: dict[str, str]) -> list:
    return [
        hass.states.get(entity_ids[key]).attributes["temperature"]
        for key in (CLIMATE_HK_1, CLIMATE_HK_2, CLIMATE_HK_3)
    ]


def _targets(hass: HomeAssistant, entity_ids: dict[str, str]) -> list:
    return [
        hass.states.get(entity_ids[key]).attributes["temperature"]
        for key in (CLIMATE_HK_1, CLIMATE_HK_2, CLIMATE_HK_3)
    ]


async def _refresh(coordinator, unit, input_values=None, holding_values=None) -> None:
    unit.input.update(input_values or {})
    unit.holding.update(holding_values or {})
    await coordinator.async_refresh()


async def test_wpmsystem_targets_follow_sg_ready_state(
    hass: HomeAssistant,
    mock_config_entry,
    mock_get_controller_model,
    mock_modbus_connection,
) -> None:
    """States 3 and 4 show the reported room target, else the load temperature or maximum."""
    unit = mock_modbus_connection.for_unit(UNIT_ID)
    entity_ids = await _setup_wpmsystem(
        hass, mock_config_entry, mock_get_controller_model, unit
    )
    coordinator = mock_config_entry.runtime_data

    assert _targets(hass, entity_ids) == [24.0, 16.0, 17.0]

    # State 3: HC 2 and HC 3 report their load temperatures as room targets.
    # HC 1 reports none, so its load temperature applies, capped at 30 as
    # the controller caps it (observed: flow target of a room target of 30).
    await _refresh(
        coordinator,
        unit,
        {
            SG_READY_STATE: 3,
            ROOM_TARGET[CLIMATE_HK_2]: 235,
            ROOM_TARGET[CLIMATE_HK_3]: 225,
        },
    )
    assert _targets(hass, entity_ids) == [30.0, 23.5, 22.5]

    # The reported room target wins over the load temperature, which is only
    # the fallback. The two load registers differ, so the preferred one shows.
    await _refresh(coordinator, unit, {ROOM_TARGET[CLIMATE_HK_2]: UNAVAILABLE})
    assert _targets(hass, entity_ids)[1] == 23.5
    await _refresh(
        coordinator,
        unit,
        holding_values={
            LOAD_TEMPERATURE_HC1_2: 230,
            LOAD_TEMPERATURE_HC2_2: UNAVAILABLE,
        },
    )
    assert _targets(hass, entity_ids)[:2] == [23.0, 22.5]
    await _refresh(
        coordinator, unit, holding_values={LOAD_TEMPERATURE_HC1_2: UNAVAILABLE}
    )
    assert _targets(hass, entity_ids)[0] == 30.0
    await _refresh(coordinator, unit, holding_values={LOAD_TEMPERATURE_HC1: 220})
    assert _targets(hass, entity_ids)[0] == 22.0
    # Nothing readable: the program target, as without SG Ready support.
    await _refresh(
        coordinator, unit, holding_values={LOAD_TEMPERATURE_HC1: UNAVAILABLE}
    )
    assert _targets(hass, entity_ids)[0] == 24.0

    # State 4: the reported room targets; HC 1 without one gets the maximum.
    await _refresh(
        coordinator,
        unit,
        {
            SG_READY_STATE: 4,
            ROOM_TARGET[CLIMATE_HK_2]: 300,
            ROOM_TARGET[CLIMATE_HK_3]: 285,
        },
    )
    assert _targets(hass, entity_ids) == [30.0, 30.0, 28.5]

    for state in (1, 2, UNAVAILABLE):
        await _refresh(coordinator, unit, {SG_READY_STATE: state})
        assert _targets(hass, entity_ids) == [24.0, 16.0, 17.0]


async def test_sg_ready_applies_only_while_the_rooms_are_heated(
    hass: HomeAssistant,
    mock_config_entry,
    mock_get_controller_model,
    mock_modbus_connection,
) -> None:
    """In standby or hot water operation the circuits keep their usual target."""
    unit = mock_modbus_connection.for_unit(UNIT_ID)
    entity_ids = await _setup_wpmsystem(
        hass, mock_config_entry, mock_get_controller_model, unit
    )
    coordinator = mock_config_entry.runtime_data

    await _refresh(
        coordinator, unit, {SG_READY_STATE: 4, ROOM_TARGET[CLIMATE_HK_2]: 300}
    )
    assert _targets(hass, entity_ids)[1] == 30.0
    for mode in (1, 5):  # standby, hot water
        await _refresh(coordinator, unit, holding_values={OPERATING_MODE: mode})
        assert _targets(hass, entity_ids)[1] == 16.0


async def test_a_missing_circuit_stays_unavailable_in_state_4(
    hass: HomeAssistant,
    mock_config_entry,
    mock_get_controller_model,
    mock_modbus_connection,
) -> None:
    """A circuit whose setpoints read unavailable does not get the maximum as target."""
    unit = mock_modbus_connection.for_unit(UNIT_ID)
    entity_ids = await _setup_wpmsystem(
        hass, mock_config_entry, mock_get_controller_model, unit
    )
    coordinator = mock_config_entry.runtime_data

    missing = {COMFORT_HK_3: UNAVAILABLE, ECO_HK_3: UNAVAILABLE}
    await _refresh(coordinator, unit, {ROOM_TARGET[CLIMATE_HK_3]: UNAVAILABLE}, missing)
    assert hass.states.get(entity_ids[CLIMATE_HK_3]).state == "unavailable"
    for state in (3, 4):
        await _refresh(coordinator, unit, {SG_READY_STATE: state})
        assert hass.states.get(entity_ids[CLIMATE_HK_3]).state == "unavailable"
        assert hass.states.get(entity_ids[CLIMATE_HK_2]).state != "unavailable"


async def test_target_changes_are_refused_in_states_3_and_4(
    hass: HomeAssistant,
    mock_config_entry,
    mock_get_controller_model,
    mock_modbus_connection,
) -> None:
    """Neither setpoint is in force then, so nothing is written."""
    unit = mock_modbus_connection.for_unit(UNIT_ID)
    entity_ids = await _setup_wpmsystem(
        hass, mock_config_entry, mock_get_controller_model, unit
    )
    coordinator = mock_config_entry.runtime_data
    writes: list[WriteEvent] = []
    unit.on_write(writes.append)

    async def set_hk2(temperature: float) -> None:
        await hass.services.async_call(
            "climate",
            "set_temperature",
            {"entity_id": entity_ids[CLIMATE_HK_2], "temperature": temperature},
            blocking=True,
        )

    for state, key in (
        (3, "sg_ready_start_recommendation"),
        (4, "sg_ready_maximum_operation"),
    ):
        await _refresh(coordinator, unit, {SG_READY_STATE: state})
        with pytest.raises(ServiceValidationError) as err:
            await set_hk2(21.0)
        assert err.value.translation_key == key
    assert writes == []

    # In standby SG Ready does not set the target, so the comfort setpoint is.
    await _refresh(coordinator, unit, holding_values={OPERATING_MODE: 1})
    await set_hk2(17.0)
    await _refresh(
        coordinator, unit, {SG_READY_STATE: 2}, {OPERATING_MODE: 2, COMFORT_HK_2: 170}
    )
    await set_hk2(18.0)
    assert [(event.register_type, event.address, event.values) for event in writes] == [
        ("holding", COMFORT_HK_2, [170]),
        ("holding", COMFORT_HK_2, [180]),
    ]


class _StubCoordinator:
    def __init__(self, api) -> None:
        self._api = api
        self.writes: list[tuple] = []
        self.refresh_generation = 0
        self.last_successful_refresh_generation = 0

        self.write_lock = asyncio.Lock()
        self._pending: dict[tuple[str, str], float] = {}

    def get_value(self, accessor):
        return accessor(self._api)

    def pending_value(self, component, field):
        # Like the coordinator: a written value counts until the device confirms it.
        return self._pending.get((component, field))

    async def write_component_value(self, component, field, value) -> None:
        self.writes.append((component, field, value))
        self._pending[(component, field)] = value


def _stub_entity(api) -> StiebelEltronWPMClimateEntity:
    entity = StiebelEltronWPMClimateEntity(
        SimpleNamespace(device_info={}),
        SimpleNamespace(entry_id="test"),
        WPM_CLIMATE_TYPES[1],
    )
    entity.coordinator = _StubCoordinator(api)
    entity.async_write_ha_state = lambda: None
    return entity


def _stub_api(sg_ready_state: int) -> SimpleNamespace:
    return SimpleNamespace(
        system_parameters=SimpleNamespace(
            operating_mode=2, comfort_temperature_hk_2=16.0, eco_temperature_hk_2=14.0
        ),
        energy_system_information=SimpleNamespace(
            sg_ready_operating_state=sg_ready_state
        ),
        extended_energy_management_settings=SimpleNamespace(
            load_temperature_hc2_2=23.5, load_temperature_hc2=22.5
        ),
        system_values=SimpleNamespace(
            room_temperatures=[SimpleNamespace(set_temperature=None)] * 5
        ),
    )


async def test_the_sg_ready_state_is_checked_under_the_write_lock() -> None:
    """A state change while the call waits for the lock is taken into account."""
    api = _stub_api(sg_ready_state=2)
    entity = _stub_entity(api)

    async with entity.coordinator.write_lock:
        task = asyncio.create_task(entity.async_set_temperature(temperature=17.0))
        await asyncio.sleep(0)
        api.energy_system_information.sg_ready_operating_state = 4
    with pytest.raises(ServiceValidationError):
        await task
    assert entity.coordinator.writes == []


async def test_a_mode_passed_along_is_written_before_the_state_check() -> None:
    """Leaving standby with the call makes SG Ready apply, so the change is refused."""
    api = _stub_api(sg_ready_state=3)
    api.system_parameters.operating_mode = 1  # standby
    entity = _stub_entity(api)

    assert entity.target_temperature == 16.0
    with pytest.raises(ServiceValidationError) as err:
        await entity.async_set_temperature(temperature=17.0, hvac_mode="auto")
    assert err.value.translation_key == "sg_ready_start_recommendation"
    assert entity.coordinator.writes == [("system_parameters", "operating_mode", 2)]
    assert entity.target_temperature == 23.5


def test_only_wpm_family_follows_sg_ready() -> None:
    """WPM 3i and LWZ report no room target and have no load temperatures."""
    assert len(WPMSYSTEM_CLIMATE_TYPES) == 5
    assert all(
        description.sg_ready_room_target_register
        and description.sg_ready_load_temp_registers
        for description in WPMSYSTEM_CLIMATE_TYPES
    )
    assert not any(
        description.sg_ready_load_temp_registers
        or description.sg_ready_room_target_register
        for description in (*WPM_3I_CLIMATE_TYPES, *LWZ_CLIMATE_TYPES)
    )


def test_sg_ready_references_resolve_against_the_wpm_api() -> None:
    """Every SG Ready accessor reads on the real WPM API."""
    unit = MockModbusConnection().for_unit(UNIT_ID)
    api = WpmStiebelEltronAPI(unit)

    for description in WPMSYSTEM_CLIMATE_TYPES:
        for accessor in description.sg_ready_load_temp_registers:
            accessor(api)
        description.sg_ready_room_target_register(api)
