"""Tests for the written values the coordinator holds until the device confirms them.

The library does not update its register cache on a write, and a write needs a
moment to reach the heat pump over CAN. Several entities read and write the
same field, so the value just written has to be shared: a follow-up command
from another entity must see it, both to show it and to decide whether a
write would change anything.
"""

import asyncio
from unittest.mock import AsyncMock

from homeassistant.components.climate.const import (
    FAN_HIGH,
    FAN_LOW,
    PRESET_ECO,
    HVACMode,
)
from homeassistant.exceptions import HomeAssistantError
from modbus_connection import ModbusError
from modbus_connection.exceptions import ClientClosedError, IllegalDataValueError
import pytest

from custom_components.stiebel_eltron_isg.climate import (
    ECO_MODE,
    StiebelEltronLWZClimateEntity,
    StiebelEltronWPMClimateEntity,
)
from custom_components.stiebel_eltron_isg.number import (
    NUMBER_TYPES_WPM,
    StiebelEltronISGNumberEntity,
)
from custom_components.stiebel_eltron_isg.select import (
    OPERATION_MODE_WPM_OPTIONS,
    StiebelEltronISGSelectEntity,
)
from custom_components.stiebel_eltron_isg.switch import StiebelEltronISGSwitch
from tests.pending import FakeApi, attach, make_coordinator, poll

COMFORT_MODE = 3
PROGRAM_MODE = 2


def _wpm_setup(operating_mode: int = COMFORT_MODE):
    """Return a coordinator with the fields the WPM HK1 entities share."""
    writes: list[tuple] = []
    api = FakeApi(
        writes,
        system_parameters={
            "operating_mode": operating_mode,
            "comfort_temperature_hk_1": 21.0,
            "eco_temperature_hk_1": 18.0,
        },
    )
    coordinator = make_coordinator(api)
    coordinator.writes = writes
    return coordinator


def _wpm_climate(coordinator) -> StiebelEltronWPMClimateEntity:
    entity = StiebelEltronWPMClimateEntity.__new__(StiebelEltronWPMClimateEntity)
    entity.write_component = "system_parameters"
    entity.eco_target_temp_write_field = "eco_temperature_hk_1"
    entity.comfort_target_temp_write_field = "comfort_temperature_hk_1"
    entity.eco_target_temp_register = lambda api: (
        api.system_parameters.eco_temperature_hk_1
    )
    entity.comfort_target_temp_register = lambda api: (
        api.system_parameters.comfort_temperature_hk_1
    )
    attach(coordinator, entity)
    return entity


def _comfort_number(coordinator) -> StiebelEltronISGNumberEntity:
    entity = StiebelEltronISGNumberEntity.__new__(StiebelEltronISGNumberEntity)
    entity.entity_description = NUMBER_TYPES_WPM[0]
    entity.modbus_register = lambda api: api.system_parameters.comfort_temperature_hk_1
    entity.write_component = "system_parameters"
    entity.write_field = "comfort_temperature_hk_1"
    attach(coordinator, entity)
    return entity


def _mode_select(coordinator) -> StiebelEltronISGSelectEntity:
    entity = StiebelEltronISGSelectEntity.__new__(StiebelEltronISGSelectEntity)
    entity._options = OPERATION_MODE_WPM_OPTIONS
    entity.modbus_register = lambda api: api.system_parameters.operating_mode
    entity.write_component = "system_parameters"
    entity.write_field = "operating_mode"
    attach(coordinator, entity)
    return entity


def _lwz_climate(day_stage: int = 3) -> StiebelEltronLWZClimateEntity:
    writes: list[tuple] = []
    api = FakeApi(
        writes,
        system_parameters={
            "operating_mode": COMFORT_MODE,
            "day_stage": day_stage,
            "night_stage": 1,
            "manual_stage": 2,
            "room_temperature_day_hk1": 21.0,
            "room_temperature_night_hk1": 18.0,
        },
    )
    coordinator = make_coordinator(api)
    coordinator.writes = writes
    entity = StiebelEltronLWZClimateEntity.__new__(StiebelEltronLWZClimateEntity)
    entity.write_component = "system_parameters"
    entity.eco_target_temp_write_field = "room_temperature_night_hk1"
    entity.comfort_target_temp_write_field = "room_temperature_day_hk1"
    entity.eco_target_temp_register = lambda api: (
        api.system_parameters.room_temperature_night_hk1
    )
    entity.comfort_target_temp_register = lambda api: (
        api.system_parameters.room_temperature_day_hk1
    )
    attach(coordinator, entity)
    return entity


# --- coordinator bookkeeping ------------------------------------------------


async def test_a_successful_write_is_held_and_published() -> None:
    """The written value is visible at once and every listener is told."""
    coordinator = _wpm_setup()
    climate = _wpm_climate(coordinator)
    number = _comfort_number(coordinator)

    await coordinator.write_component_value(
        "system_parameters", "comfort_temperature_hk_1", 22.0
    )

    assert (
        coordinator.pending_value("system_parameters", "comfort_temperature_hk_1")
        == 22.0
    )
    assert climate.published_states == 1
    assert number.published_states == 1


async def test_a_failed_write_is_not_held() -> None:
    """A rejected write leaves the device's value in place."""
    coordinator = _wpm_setup()
    coordinator._api.system_parameters.write = AsyncMock(side_effect=ModbusError("x"))

    with pytest.raises(HomeAssistantError):
        await coordinator.write_component_value(
            "system_parameters", "comfort_temperature_hk_1", 22.0
        )

    assert (
        coordinator.pending_value("system_parameters", "comfort_temperature_hk_1")
        is None
    )


async def test_only_a_poll_started_after_the_write_releases_it() -> None:
    """A poll in flight during the write may have read the old registers."""
    coordinator = _wpm_setup()

    async def write_while_polling() -> None:
        await coordinator.write_component_value(
            "system_parameters", "comfort_temperature_hk_1", 22.0
        )

    await poll(coordinator, during=write_while_polling)
    assert (
        coordinator.pending_value("system_parameters", "comfort_temperature_hk_1")
        == 22.0
    )

    await poll(coordinator, success=False)
    assert (
        coordinator.pending_value("system_parameters", "comfort_temperature_hk_1")
        == 22.0
    )

    await poll(coordinator)
    assert (
        coordinator.pending_value("system_parameters", "comfort_temperature_hk_1")
        is None
    )


def test_pending_value_without_a_write_target() -> None:
    """Read-only descriptions have no field to look up."""
    coordinator = _wpm_setup()

    assert coordinator.pending_value(None, "comfort_temperature_hk_1") is None
    assert coordinator.pending_value("system_parameters", None) is None


# --- command sequences across entities ---------------------------------------


async def test_a_setpoint_after_a_mode_change_goes_to_the_new_mode() -> None:
    """Set eco, then 19 degrees: the eco field is written, not the comfort one."""
    climate = _wpm_climate(_wpm_setup())

    await climate.async_set_preset_mode("eco")
    assert climate.preset_mode == "eco"
    assert climate.native_target_temperature == 18.0

    await climate.async_set_temperature(temperature=19.0)

    assert climate.coordinator.writes == [
        ("system_parameters", "operating_mode", ECO_MODE),
        ("system_parameters", "eco_temperature_hk_1", 19.0),
    ]
    assert climate.native_target_temperature == 19.0


async def test_a_mode_can_be_changed_back_before_the_next_poll() -> None:
    """Switching back to the mode the device still reports must still write."""
    climate = _wpm_climate(_wpm_setup())

    await climate.async_set_preset_mode("eco")
    await climate.async_set_preset_mode("comfort")
    await climate.async_set_hvac_mode(HVACMode.OFF)
    await climate.async_set_hvac_mode(HVACMode.AUTO)

    assert [value for _, field, value in climate.coordinator.writes] == [
        ECO_MODE,
        COMFORT_MODE,
        5,
        PROGRAM_MODE,
    ]


async def test_the_number_and_the_climate_entity_share_a_setpoint() -> None:
    """A correction through the other entity must not be dropped as unchanged."""
    coordinator = _wpm_setup()
    climate = _wpm_climate(coordinator)
    number = _comfort_number(coordinator)

    await number.async_set_native_value(22.0)
    assert climate.native_target_temperature == 22.0

    await climate.async_set_temperature(temperature=21.0)

    assert coordinator.writes == [
        ("system_parameters", "comfort_temperature_hk_1", 22.0),
        ("system_parameters", "comfort_temperature_hk_1", 21.0),
    ]
    assert number.native_value == 21.0


async def test_the_select_and_the_climate_entity_share_the_mode() -> None:
    """A mode set through the select is the mode the climate entity acts on."""
    coordinator = _wpm_setup()
    climate = _wpm_climate(coordinator)
    select = _mode_select(coordinator)

    await select.async_select_option("eco")
    assert climate.preset_mode == "eco"

    await climate.async_set_preset_mode("comfort")

    assert coordinator.writes == [
        ("system_parameters", "operating_mode", ECO_MODE),
        ("system_parameters", "operating_mode", COMFORT_MODE),
    ]
    assert select.current_option == "comfort"


async def test_a_fan_stage_can_be_changed_back_before_the_next_poll() -> None:
    """High, low, high: the second change must not be dropped as unchanged."""
    climate = _lwz_climate(day_stage=3)

    await climate.async_set_fan_mode(FAN_LOW)
    assert climate.fan_mode == FAN_LOW

    await climate.async_set_fan_mode(FAN_HIGH)

    assert climate.coordinator.writes == [
        ("system_parameters", "day_stage", 1),
        ("system_parameters", "day_stage", 3),
    ]


async def test_the_device_answer_replaces_the_written_mode() -> None:
    """The controller refused the mode; the next poll shows what it kept."""
    coordinator = _wpm_setup()
    climate = _wpm_climate(coordinator)
    select = _mode_select(coordinator)

    await select.async_select_option("eco")
    await poll(coordinator)

    assert climate.preset_mode == "comfort"
    assert select.current_option == "comfort"


async def test_overlapping_writes_to_one_field_see_each_other() -> None:
    """A command arriving while another entity's write is in flight is not dropped.

    Home Assistant serialises service calls within a platform only, so the
    number and the climate entity can write the same field at the same time.
    """
    coordinator = _wpm_setup()
    climate = _wpm_climate(coordinator)
    number = _comfort_number(coordinator)
    device = coordinator._api.system_parameters
    device_write = device.write
    release = asyncio.Event()

    async def slow_write(field: str, value: float) -> None:
        await release.wait()
        await device_write(field, value)

    device.write = slow_write

    first = asyncio.create_task(number.async_set_native_value(22.0))
    await asyncio.sleep(0)
    second = asyncio.create_task(climate.async_set_temperature(temperature=21.0))
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(first, second)

    assert coordinator.writes == [
        ("system_parameters", "comfort_temperature_hk_1", 22.0),
        ("system_parameters", "comfort_temperature_hk_1", 21.0),
    ]


async def _fail(
    coordinator, command, error=None, component="system_parameters"
) -> None:
    """Run a command whose write fails, by default because the reply is lost."""
    target = getattr(coordinator._api, component)
    write = target.write
    target.write = AsyncMock(side_effect=error or ModbusError("no reply"))
    with pytest.raises((HomeAssistantError, asyncio.CancelledError)):
        await command
    target.write = write


async def test_turn_on_is_sent_after_a_turn_off_without_reply() -> None:
    """The heat pump may be off although the last poll still says it runs."""
    coordinator = _wpm_setup(PROGRAM_MODE)
    climate = _wpm_climate(coordinator)
    await _fail(coordinator, climate.async_turn_off())

    assert climate.hvac_mode is HVACMode.AUTO
    await climate.async_turn_on()

    assert coordinator.writes == [("system_parameters", "operating_mode", PROGRAM_MODE)]


async def test_turn_on_restores_the_running_mode_after_a_lost_reply() -> None:
    """Comfort operation is written again, not replaced by the program."""
    coordinator = _wpm_setup(COMFORT_MODE)
    climate = _wpm_climate(coordinator)
    await climate.async_turn_on()
    assert coordinator.writes == []

    await _fail(coordinator, climate.async_turn_off())
    await climate.async_turn_on()

    assert coordinator.writes == [("system_parameters", "operating_mode", COMFORT_MODE)]


@pytest.mark.parametrize("through_number", [True, False])
async def test_a_setpoint_is_restored_after_a_write_without_reply(
    through_number: bool,
) -> None:
    """Every entity sharing the field sends the correcting command."""
    coordinator = _wpm_setup()
    climate = _wpm_climate(coordinator)
    number = _comfort_number(coordinator)
    await _fail(coordinator, climate.async_set_temperature(temperature=25.0))

    if through_number:
        await number.async_set_native_value(21.0)
    else:
        await climate.async_set_temperature(temperature=21.0)

    expected = [("system_parameters", "comfort_temperature_hk_1", 21.0)]
    assert coordinator.writes == expected

    # The restored value is known again, so it is not written twice.
    await climate.async_set_temperature(temperature=21.0)
    await poll(coordinator)
    await number.async_set_native_value(21.0)
    assert coordinator.writes == expected


async def test_the_mode_select_corrects_a_write_without_reply() -> None:
    """The select compares options, and still sends the correcting one."""
    coordinator = _wpm_setup(COMFORT_MODE)
    select = _mode_select(coordinator)
    shown = select.current_option
    other = OPERATION_MODE_WPM_OPTIONS[ECO_MODE]
    await _fail(coordinator, select.async_select_option(other))

    await select.async_select_option(shown)

    assert coordinator.writes == [("system_parameters", "operating_mode", COMFORT_MODE)]


async def test_a_switch_corrects_a_write_without_reply() -> None:
    """A switch whose turn-on got no reply can be turned off again."""
    writes: list[tuple] = []
    coordinator = make_coordinator(
        FakeApi(writes, energy_management_settings={"sg_ready_input_1": False})
    )
    coordinator.writes = writes
    switch = StiebelEltronISGSwitch.__new__(StiebelEltronISGSwitch)
    switch.modbus_register = lambda api: api.energy_management_settings.sg_ready_input_1
    switch.write_component = "energy_management_settings"
    switch.write_field = "sg_ready_input_1"
    attach(coordinator, switch)
    await _fail(
        coordinator, switch.async_turn_on(), component="energy_management_settings"
    )

    await switch.async_turn_off()

    assert writes == [("energy_management_settings", "sg_ready_input_1", 0)]

    # The register is decoded to a bool, which has to confirm the written 0.
    await poll(coordinator)
    assert not coordinator.may_hold_another_value(
        "energy_management_settings", "sg_ready_input_1", 1
    )


async def test_a_fan_stage_is_restored_after_a_write_without_reply() -> None:
    """The fan stage takes the same comparison as the setpoints."""
    climate = _lwz_climate(day_stage=3)
    coordinator = climate.coordinator
    await _fail(coordinator, climate.async_set_fan_mode(FAN_LOW))

    await climate.async_set_fan_mode(FAN_HIGH)

    assert coordinator.writes == [("system_parameters", "day_stage", 3)]


async def test_a_change_back_is_sent_when_the_poll_read_the_old_value() -> None:
    """A poll right after a write can read the register before it changed."""
    coordinator = _wpm_setup()
    climate = _wpm_climate(coordinator)
    await climate.async_set_temperature(temperature=25.0)
    await poll(coordinator)
    assert climate.target_temperature == 21.0

    await climate.async_set_temperature(temperature=21.0)

    assert [value for *_, value in coordinator.writes] == [25.0, 21.0]


async def test_a_value_changed_at_the_device_is_not_written_again() -> None:
    """Once a poll reported the written value, the device's own value counts."""
    coordinator = _wpm_setup()
    climate = _wpm_climate(coordinator)
    await climate.async_set_temperature(temperature=25.0)
    coordinator._api.system_parameters.comfort_temperature_hk_1 = 25.0
    await poll(coordinator)
    coordinator._api.system_parameters.comfort_temperature_hk_1 = 21.0
    await poll(coordinator)
    coordinator.writes.clear()

    await climate.async_set_temperature(temperature=21.0)

    assert coordinator.writes == []


async def test_a_poll_already_running_does_not_confirm_a_write() -> None:
    """It may have read the written value before an earlier write changed it."""
    coordinator = _wpm_setup()
    climate = _wpm_climate(coordinator)

    async def write_while_polling() -> None:
        await climate.async_set_temperature(temperature=25.0)
        coordinator._api.system_parameters.comfort_temperature_hk_1 = 25.0

    await poll(coordinator, during=write_while_polling)

    assert coordinator.may_hold_another_value(
        "system_parameters", "comfort_temperature_hk_1", 21.0
    )


async def test_a_cancelled_write_may_have_reached_the_device() -> None:
    """A script that is stopped cancels the call, not the request on the wire."""
    coordinator = _wpm_setup()
    climate = _wpm_climate(coordinator)
    component = coordinator._api.system_parameters
    write = component.write
    component.write = AsyncMock(side_effect=asyncio.CancelledError)
    with pytest.raises(asyncio.CancelledError):
        await climate.async_set_temperature(temperature=25.0)
    component.write = write

    await climate.async_set_temperature(temperature=21.0)

    assert [value for *_, value in coordinator.writes] == [21.0]


async def test_a_value_refused_locally_never_reached_the_device() -> None:
    """The library checks the range before it sends anything."""
    coordinator = _wpm_setup()
    coordinator._api.system_parameters.write = AsyncMock(side_effect=ValueError)
    with pytest.raises(HomeAssistantError):
        await coordinator.write_component_value(
            "system_parameters", "comfort_temperature_hk_1", 99.0
        )

    assert not coordinator.may_hold_another_value(
        "system_parameters", "comfort_temperature_hk_1", 21.0
    )


@pytest.mark.parametrize(
    "error",
    [ModbusError("no reply"), ClientClosedError("closed"), asyncio.CancelledError()],
)
@pytest.mark.parametrize("poll_between", [True, False])
async def test_a_failed_correction_can_be_repeated(
    error: BaseException, poll_between: bool
) -> None:
    """A second failure must not hide what the first write may have done."""
    coordinator = _wpm_setup(COMFORT_MODE)
    climate = _wpm_climate(coordinator)
    await _fail(coordinator, climate.async_turn_off())
    await _fail(coordinator, climate.async_turn_on(), error)
    if poll_between:
        await poll(coordinator)

    await climate.async_turn_on()
    await climate.async_turn_on()

    assert coordinator.writes == [("system_parameters", "operating_mode", COMFORT_MODE)]


async def test_a_refused_write_does_not_cause_another_one() -> None:
    """The device answered that it did not take the value over."""
    coordinator = _wpm_setup()
    climate = _wpm_climate(coordinator)
    await _fail(
        coordinator,
        climate.async_set_temperature(temperature=25.0),
        IllegalDataValueError("refused"),
    )

    await climate.async_set_temperature(temperature=21.0)

    assert coordinator.writes == []


@pytest.mark.parametrize("reply_lost", [True, False])
async def test_turn_on_keeps_a_running_mode_no_poll_reported_yet(
    reply_lost: bool,
) -> None:
    """Between two running modes the heat pump is on either way."""
    coordinator = _wpm_setup(PROGRAM_MODE)
    climate = _wpm_climate(coordinator)
    if reply_lost:
        await _fail(coordinator, climate.async_set_preset_mode(PRESET_ECO))
    else:
        await climate.async_set_preset_mode(PRESET_ECO)
        await poll(coordinator)
        coordinator.writes.clear()

    await climate.async_turn_on()

    assert coordinator.writes == []


async def test_turn_on_writes_the_running_mode_that_was_requested() -> None:
    """The program must not replace eco operation chosen while standing by."""
    coordinator = _wpm_setup(1)
    climate = _wpm_climate(coordinator)
    await _fail(coordinator, climate.async_set_preset_mode(PRESET_ECO))

    await climate.async_turn_on()

    assert coordinator.writes == [("system_parameters", "operating_mode", ECO_MODE)]


async def test_a_value_confirmed_during_a_failing_write_stays_confirmed() -> None:
    """The failed write must not bring back what a poll settled meanwhile."""
    coordinator = _wpm_setup(PROGRAM_MODE)
    climate = _wpm_climate(coordinator)
    component = coordinator._api.system_parameters
    await climate.async_set_preset_mode(PRESET_ECO)
    component.operating_mode = ECO_MODE

    async def poll_then_lose_the_reply(field: str, value: float) -> None:
        await poll(coordinator)
        raise ModbusError("no reply")

    await _fail(coordinator, climate.async_turn_off(), poll_then_lose_the_reply)
    component.operating_mode = COMFORT_MODE
    await poll(coordinator)
    coordinator.writes.clear()

    await climate.async_turn_on()

    assert coordinator.writes == [("system_parameters", "operating_mode", COMFORT_MODE)]
