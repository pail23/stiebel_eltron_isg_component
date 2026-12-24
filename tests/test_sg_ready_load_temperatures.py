"""SG Ready load temperature number entities on the WPM family."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from modbus_connection.mock import WriteEvent
from pystiebeleltron import UNAVAILABLE, ControllerModel
from pystiebeleltron.wpm import (
    WPM_HOLDING_RANGES,
    WPM_INPUT_RANGES,
    WpmStiebelEltronAPI,
)
import pytest

from custom_components.stiebel_eltron_isg import number as number_module
from custom_components.stiebel_eltron_isg.const import (
    COMFORT_TEMPERATURE_TARGET_HK2,
    DOMAIN,
    SG_READY_LOAD_TEMPERATURE_BUFFER,
    SG_READY_LOAD_TEMPERATURE_HK1,
    SG_READY_LOAD_TEMPERATURE_HK2,
    SG_READY_LOAD_TEMPERATURE_HK3,
    SG_READY_LOAD_TEMPERATURE_HK4,
    SG_READY_LOAD_TEMPERATURE_HK5,
    SG_READY_LOAD_TEMPERATURE_WATER,
    UNIT_ID,
)
from custom_components.stiebel_eltron_isg.coordinator import CONTROLLER_FAMILIES
from custom_components.stiebel_eltron_isg.entity import build_unique_id

# key, holding register (0-based like the library), raw value, ISG range
LOAD_TEMPERATURES = [
    (SG_READY_LOAD_TEMPERATURE_HK1, 4271, 500, (20, 50)),
    (SG_READY_LOAD_TEMPERATURE_HK2, 4272, 240, (20, 30)),
    (SG_READY_LOAD_TEMPERATURE_HK3, 4273, 235, (20, 30)),
    (SG_READY_LOAD_TEMPERATURE_HK4, 4274, 230, (20, 30)),
    (SG_READY_LOAD_TEMPERATURE_HK5, 4275, 225, (20, 30)),
    (SG_READY_LOAD_TEMPERATURE_BUFFER, 4276, 230, (20, 50)),
    (SG_READY_LOAD_TEMPERATURE_WATER, 4277, 550, (40, 65)),
]


async def _setup_wpmsystem(
    hass, mock_config_entry, mock_get_controller_model, unit, load_temperatures
):
    """Set up a WPMsystem with the given raw load temperature registers."""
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
    raw["holding"].update(load_temperatures)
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


def _load_entity_ids(hass: HomeAssistant, mock_config_entry) -> dict[str, str | None]:
    registry = er.async_get(hass)
    return {
        key: registry.async_get_entity_id(
            "number", DOMAIN, build_unique_id(mock_config_entry, key)
        )
        for key, *_ in LOAD_TEMPERATURES
    }


async def test_no_load_temperatures_while_the_block_is_not_served(
    hass: HomeAssistant,
    mock_config_entry,
    mock_get_controller_model,
    mock_modbus_connection,
) -> None:
    """A controller that refuses 4271-4277 gets no load temperatures, the rest stays."""
    unit = mock_modbus_connection.for_unit(UNIT_ID)
    await _setup_wpmsystem(
        hass,
        mock_config_entry,
        mock_get_controller_model,
        unit,
        {address: UNAVAILABLE for _, address, _, _ in LOAD_TEMPERATURES},
    )
    coordinator = mock_config_entry.runtime_data

    assert set(_load_entity_ids(hass, mock_config_entry).values()) == {None}
    registry = er.async_get(hass)
    comfort_hk2 = registry.async_get_entity_id(
        "number",
        DOMAIN,
        build_unique_id(mock_config_entry, COMFORT_TEMPERATURE_TARGET_HK2),
    )
    assert hass.states.get(comfort_hk2).state != "unavailable"

    # Once the block answers, for example after a controller restart, they come.
    for _, address, value, _ in LOAD_TEMPERATURES:
        unit.holding[address] = value
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    entity_ids = _load_entity_ids(hass, mock_config_entry)
    assert None not in entity_ids.values()
    assert (
        float(hass.states.get(entity_ids[SG_READY_LOAD_TEMPERATURE_HK2]).state) == 24.0
    )


async def test_fractional_and_out_of_range_writes(
    hass: HomeAssistant,
    mock_config_entry,
    mock_get_controller_model,
    mock_modbus_connection,
) -> None:
    """Tenths are written as they are; values outside the ISG range are refused."""
    unit = mock_modbus_connection.for_unit(UNIT_ID)
    await _setup_wpmsystem(
        hass,
        mock_config_entry,
        mock_get_controller_model,
        unit,
        {address: value for _, address, value, _ in LOAD_TEMPERATURES},
    )
    entity_id = _load_entity_ids(hass, mock_config_entry)[SG_READY_LOAD_TEMPERATURE_HK2]
    writes: list[WriteEvent] = []
    unit.on_write(writes.append)

    async def set_value(value: float) -> None:
        await hass.services.async_call(
            "number",
            "set_value",
            {"entity_id": entity_id, "value": value},
            blocking=True,
        )

    await set_value(23.5)
    for outside in (19.9, 30.1):
        with pytest.raises(ServiceValidationError):
            await set_value(outside)
    assert [(event.address, event.values) for event in writes] == [(4272, [235])]
    assert float(hass.states.get(entity_id).state) == 23.5


async def test_wpmsystem_load_temperatures_read_and_write(
    hass: HomeAssistant,
    mock_config_entry,
    mock_get_controller_model,
    mock_modbus_connection,
) -> None:
    """Each entity reads its own register and writes back to it."""
    unit = mock_modbus_connection.for_unit(UNIT_ID)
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
    raw["holding"].update({
        address: value for _, address, value, _ in LOAD_TEMPERATURES
    })
    unit.load_raw(raw)
    api = WpmStiebelEltronAPI(unit)
    mock_get_controller_model.return_value = ControllerModel.WPMsystem
    mock_config_entry.add_to_hass(hass)

    # HK 4 and HK 5 are disabled by default; enable them to check their registers.
    registry = er.async_get(hass)
    for key in (SG_READY_LOAD_TEMPERATURE_HK4, SG_READY_LOAD_TEMPERATURE_HK5):
        registry.async_get_or_create(
            "number",
            DOMAIN,
            build_unique_id(mock_config_entry, key),
            config_entry=mock_config_entry,
        )

    with patch(
        "custom_components.stiebel_eltron_isg.coordinator.WpmStiebelEltronAPI",
        return_value=api,
    ):
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    writes: list[WriteEvent] = []
    unit.on_write(writes.append)
    for key, address, value, (low, high) in LOAD_TEMPERATURES:
        entity_id = registry.async_get_entity_id(
            "number", DOMAIN, build_unique_id(mock_config_entry, key)
        )
        state = hass.states.get(entity_id)
        assert float(state.state) == value / 10
        assert (state.attributes["min"], state.attributes["max"]) == (low, high)

        await hass.services.async_call(
            "number",
            "set_value",
            {"entity_id": entity_id, "value": low + 1},
            blocking=True,
        )
        assert (writes[-1].register_type, writes[-1].address, writes[-1].values) == (
            "holding",
            address,
            [(low + 1) * 10],
        )
    assert len(writes) == len(LOAD_TEMPERATURES)


def test_hk4_and_hk5_load_temperatures_are_disabled_by_default() -> None:
    """Like the other circuit 4/5 entities, they need the extension module."""
    enabled = {
        description.key: description.entity_registry_enabled_default
        for description in (
            *number_module.SG_READY_LOAD_TEMPERATURE_NUMBER_TYPES,
            *number_module.SG_READY_LOAD_TEMPERATURE_NUMBER_TYPES_HK4_HK5,
        )
    }
    assert enabled == {
        SG_READY_LOAD_TEMPERATURE_HK1: True,
        SG_READY_LOAD_TEMPERATURE_HK2: True,
        SG_READY_LOAD_TEMPERATURE_HK3: True,
        SG_READY_LOAD_TEMPERATURE_HK4: False,
        SG_READY_LOAD_TEMPERATURE_HK5: False,
        SG_READY_LOAD_TEMPERATURE_BUFFER: True,
        SG_READY_LOAD_TEMPERATURE_WATER: True,
    }


HK4_HK5 = {SG_READY_LOAD_TEMPERATURE_HK4, SG_READY_LOAD_TEMPERATURE_HK5}
ALL_KEYS = {key for key, *_ in LOAD_TEMPERATURES}


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        (ControllerModel.WPMsystem, ALL_KEYS),
        (ControllerModel.WPM_3, ALL_KEYS - HK4_HK5),
        (ControllerModel.LWZ_R290, ALL_KEYS - HK4_HK5),
        (ControllerModel.WPM_3i, set()),
        (ControllerModel.LWZ, set()),
    ],
)
async def test_load_temperatures_per_controller_model(model, expected) -> None:
    """The WPM family gets the load temperatures, circuits 4/5 only on WPMsystem."""
    entry = SimpleNamespace(
        runtime_data=SimpleNamespace(model=model, family=CONTROLLER_FAMILIES[model])
    )
    add_entities = MagicMock()
    with (
        patch.object(
            number_module,
            "StiebelEltronISGNumberEntity",
            side_effect=lambda coordinator, config_entry, description: description.key,
        ),
        # Optional blocks are added once the controller serves them.
        patch.object(number_module, "async_add_when_served") as add_when_served,
    ):
        await number_module.async_setup_entry(None, entry, add_entities)

    added = {key for call in add_entities.call_args_list for key in call.args[0]}
    assert not added & ALL_KEYS
    when_served = {
        description.key
        for call in add_when_served.call_args_list
        if call.args[1] == "extended_energy_management_settings"
        for description in call.args[2]
    }
    assert when_served == expected
