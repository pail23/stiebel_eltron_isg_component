"""Exercise the WPM-2 library and all platforms through a real config entry."""

from unittest.mock import MagicMock

from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from modbus_connection import IllegalDataAddressError
from modbus_connection.mock import MockModbusConnection
from pystiebeleltron import ControllerModel
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.stiebel_eltron_isg.binary_sensor import (
    WPM2_BINARY_SENSOR_TYPES,
    WPM2_SG_BINARY_SENSOR_TYPES,
)
from custom_components.stiebel_eltron_isg.const import (
    COMPRESSOR_HEATING,
    COOLING_RUNTIME,
    DOMAIN,
    FLOW_TEMPERATURE_WP1,
    UNIT_ID,
)
from custom_components.stiebel_eltron_isg.coordinator import ControllerFamily
from custom_components.stiebel_eltron_isg.entity import build_unique_id
from custom_components.stiebel_eltron_isg.sensor import WPM2_SENSOR_TYPES

wpm2 = pytest.importorskip("pystiebeleltron.wpm2")


def _entries(
    hass: HomeAssistant, entry: MockConfigEntry
) -> dict[str, er.RegistryEntry]:
    return {
        item.unique_id: item
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }


async def test_wpm2_read_only_entry(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_get_controller_model: MagicMock,
    mock_modbus_connection: MockModbusConnection,
) -> None:
    """The WPM-2 entry only creates readable entities, including optional SG inputs."""
    mock_get_controller_model.return_value = ControllerModel.WPM_2
    unit = mock_modbus_connection.for_unit(UNIT_ID)
    on_write = MagicMock()
    unit.on_write(on_write)
    unit.input.update({
        5001: 165,
        542: 341,
        2502: 0,
        2503: 0,
        3539: 123,
        3544: 500,
        5002: 0x8000,
        5003: 0x8000,
    })
    entry = mock_config_entry
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    assert coordinator.family is ControllerFamily.WPM_2
    assert isinstance(coordinator._api, wpm2.Wpm2StiebelEltronAPI)
    entries = _entries(hass, entry)
    assert {item.domain for item in entries.values()} == {"sensor", "binary_sensor"}
    expected = WPM2_SENSOR_TYPES + WPM2_BINARY_SENSOR_TYPES
    assert set(entries) == {build_unique_id(entry, desc.key) for desc in expected}
    assert build_unique_id(entry, COOLING_RUNTIME) not in entries
    for desc in expected:
        item = entries[build_unique_id(entry, desc.key)]
        if desc.key in {"wpm2_status", "wpm2_bus"}:
            assert item.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        elif desc.entity_registry_enabled_default:
            assert hass.states.get(item.entity_id) is not None, desc.key

    def state(key: str) -> str:
        value = hass.states.get(entries[build_unique_id(entry, key)].entity_id)
        assert value is not None
        return value.state

    assert float(state(FLOW_TEMPERATURE_WP1)) == 34.1
    assert float(state(COMPRESSOR_HEATING)) == 123
    bits = {
        "wpm2_compressor": 1,
        "wpm2_buffer_pump": 64,
        "wpm2_nhz1": 4096,
        "wpm2_nhz2": 8192,
    }
    for status in (1, 64, 65, 4096, 8192, 0):
        unit.input[2502] = status
        await coordinator.async_refresh()
        for key, mask in bits.items():
            assert state(key) == (STATE_ON if status & mask else STATE_OFF)

    unit.input.update({5002: 0, 5003: 1})
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    entries = _entries(hass, entry)
    assert set(entries) == {
        build_unique_id(entry, desc.key)
        for desc in expected + WPM2_SG_BINARY_SENSOR_TYPES
    }
    assert state("wpm2_sg_input_1") == STATE_OFF
    assert state("wpm2_sg_input_2") == STATE_ON

    with pytest.raises(HomeAssistantError) as reset:
        await coordinator.async_reset_heatpump()
    assert reset.value.translation_domain == DOMAIN
    assert reset.value.translation_key == "write_unsupported"
    with pytest.raises(HomeAssistantError) as write:
        await coordinator.write_component_value(
            "system_parameters", "operating_mode", 1
        )
    assert write.value.translation_key == "write_unsupported"
    on_write.assert_not_called()


async def test_wpm2_refused_sg_inputs(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_get_controller_model: MagicMock,
    mock_modbus_connection: MockModbusConnection,
) -> None:
    """A refused SG block leaves a working entry without SG binary sensors."""
    mock_get_controller_model.return_value = ControllerModel.WPM_2
    unit = mock_modbus_connection.for_unit(UNIT_ID)
    unit.fail_read(5002, IllegalDataAddressError(), register_type="input")
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await mock_config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert mock_config_entry.runtime_data.last_update_success
    entries = _entries(hass, mock_config_entry)
    assert build_unique_id(mock_config_entry, "wpm2_compressor") in entries
    for desc in WPM2_SG_BINARY_SENSOR_TYPES:
        assert build_unique_id(mock_config_entry, desc.key) not in entries
