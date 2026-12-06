"""Hardware-specific WPM-2 behavior without changing other WPM profiles."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from homeassistant.exceptions import HomeAssistantError
from pystiebeleltron import ControllerModel
from pystiebeleltron.wpm import WpmStiebelEltronAPI
from pystiebeleltron.wpm2 import Wpm2StiebelEltronAPI
import pytest

from custom_components.stiebel_eltron_isg.binary_sensor import WPM2_BINARY_SENSOR_TYPES
from custom_components.stiebel_eltron_isg.button import async_setup_entry
from custom_components.stiebel_eltron_isg.coordinator import (
    CONTROLLER_FAMILIES,
    ControllerFamily,
    StiebelEltronDataCoordinator,
    create_api,
)


def test_factory_routes_wpm2_only(mock_modbus_connection):
    unit = mock_modbus_connection.for_unit(1)
    assert CONTROLLER_FAMILIES[ControllerModel.WPM_2] is ControllerFamily.WPM
    assert isinstance(
        create_api(ControllerFamily.WPM, unit, ControllerModel.WPM_2),
        Wpm2StiebelEltronAPI,
    )
    assert type(create_api(ControllerFamily.WPM, unit)) is WpmStiebelEltronAPI


@pytest.mark.parametrize("status", [0, 1, 64, 65, 4096, 8192])
def test_wpm2_status_bits(status):
    api = SimpleNamespace(system_state=SimpleNamespace(operating_status_wpm_3=status))
    expected = {
        "wpm2_compressor": 0,
        "wpm2_buffer_pump": 6,
        "wpm2_nhz1": 12,
        "wpm2_nhz2": 13,
    }
    for description in WPM2_BINARY_SENSOR_TYPES:
        if description.key in expected:
            assert description.bit_number == expected[description.key]
            assert description.modbus_register(api) == status


async def test_wpm2_does_not_expose_or_write_generic_reset():
    add_entities = MagicMock()
    coordinator = StiebelEltronDataCoordinator.__new__(StiebelEltronDataCoordinator)
    coordinator._model = ControllerModel.WPM_2
    coordinator.write_component_value = AsyncMock()
    await async_setup_entry(
        MagicMock(), SimpleNamespace(runtime_data=coordinator), add_entities
    )
    add_entities.assert_not_called()
    with pytest.raises(HomeAssistantError, match="not supported on WPM-2"):
        await coordinator.async_reset_heatpump()
    coordinator.write_component_value.assert_not_awaited()
