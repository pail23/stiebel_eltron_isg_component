"""LWZ fan services against the released library and mock Modbus."""

from unittest.mock import patch

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pystiebeleltron import ControllerModel
from pystiebeleltron.lwz import LwzStiebelEltronAPI
import pytest

from custom_components.stiebel_eltron_isg.const import DOMAIN, UNIT_ID
from custom_components.stiebel_eltron_isg.entity import build_unique_id


@pytest.fixture
def lwz_fan_setup(
    hass, mock_config_entry, mock_get_controller_model, mock_modbus_connection
):
    async def setup(model, mode, stage=2):
        mock_get_controller_model.return_value = model
        unit = mock_modbus_connection.for_unit(UNIT_ID)
        unit.load_raw({
            "holding": {
                1000: mode,
                1001: 210,
                1002: 180,
                1017: stage if mode == 3 else 1,
                1018: stage if mode == 4 else 0,
                1019: 1,
                1020: stage if mode == 14 else 0,
            }
        })
        writes = []
        unit.on_write(writes.append)
        mock_config_entry.add_to_hass(hass)
        with patch(
            "custom_components.stiebel_eltron_isg.coordinator.LwzStiebelEltronAPI",
            LwzStiebelEltronAPI,
        ):
            assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()
        entity_id = er.async_get(hass).async_get_entity_id(
            "climate", DOMAIN, build_unique_id(mock_config_entry, "climate_hk_1")
        )
        assert entity_id is not None
        return unit, writes, entity_id

    return setup


@pytest.mark.parametrize("model", [ControllerModel.LWZ, ControllerModel.LWZ_x04_SOL])
@pytest.mark.parametrize(
    "mode_and_address",
    [(3, 1017), (4, 1018), (14, 1020)],
    ids=["comfort", "eco", "manual"],
)
async def test_fan_service_uses_active_stage_only(
    hass, mock_config_entry, lwz_fan_setup, model, mode_and_address
):
    mode, address = mode_and_address
    unit, writes, entity_id = await lwz_fan_setup(model, mode)
    original = {a: unit.holding[a] for a in (1017, 1018, 1019, 1020)}
    assert hass.states.get(entity_id).attributes["fan_mode"] == "medium"

    async def set_fan(value):
        await hass.services.async_call(
            "climate",
            "set_fan_mode",
            {"entity_id": entity_id, "fan_mode": value},
            blocking=True,
        )

    await set_fan("medium")
    assert writes == []
    await set_fan("high")
    assert [(w.register_type, w.address, w.values) for w in writes] == [
        ("holding", address, [3])
    ]
    assert all(unit.holding[a] == v for a, v in original.items() if a != address)
    await mock_config_entry.runtime_data.modbus.async_refresh()
    assert hass.states.get(entity_id).attributes["fan_mode"] == "high"
    await set_fan("high")
    assert len(writes) == 1


async def test_manual_stage_unavailable_and_mode_change(
    hass, mock_config_entry, lwz_fan_setup
):
    unit, writes, entity_id = await lwz_fan_setup(ControllerModel.LWZ, 14, 0x8000)
    assert hass.states.get(entity_id).attributes.get("fan_mode") is None
    await hass.services.async_call(
        "climate",
        "set_fan_mode",
        {"entity_id": entity_id, "fan_mode": "medium"},
        blocking=True,
    )
    assert [(w.address, w.values) for w in writes] == [(1020, [2])]
    coordinator = mock_config_entry.runtime_data.modbus
    await coordinator.async_refresh()
    assert hass.states.get(entity_id).attributes["fan_mode"] == "medium"
    unit.holding[1000] = 3
    await coordinator.async_refresh()
    assert hass.states.get(entity_id).attributes["fan_mode"] == "low"
    assert unit.holding[1020] == 2


async def test_unknown_mode_hides_the_fan_and_rejects_writes(
    hass, mock_config_entry, lwz_fan_setup
):
    """Without a known mode there is no stage to show, and none to write to.

    Every operating mode runs its own fan stage. Falling back to the day stage
    would show the wrong one and send the write to it.
    """
    unit, writes, entity_id = await lwz_fan_setup(ControllerModel.LWZ, 0x8000)
    assert hass.states.get(entity_id).attributes.get("fan_mode") is None

    with pytest.raises(HomeAssistantError, match="operating mode"):
        await hass.services.async_call(
            "climate",
            "set_fan_mode",
            {"entity_id": entity_id, "fan_mode": "medium"},
            blocking=True,
        )
    assert writes == []
    assert unit.holding[1019] == 1


async def test_turn_on_selects_automatic_not_manual(hass, lwz_fan_setup):
    """Home Assistant's default turn_on would pick HEAT, which is manual mode."""
    _unit, writes, entity_id = await lwz_fan_setup(ControllerModel.LWZ, 5)
    assert hass.states.get(entity_id).state == "off"

    await hass.services.async_call(
        "climate", "turn_on", {"entity_id": entity_id}, blocking=True
    )

    assert [(w.register_type, w.address, w.values) for w in writes] == [
        ("holding", 1000, [11])
    ]
    assert hass.states.get(entity_id).state == "auto"


async def test_turn_on_keeps_eco_on_a_running_unit(hass, lwz_fan_setup):
    """Eco shows as AUTO: the unit is on, so turn_on has nothing to switch."""
    unit, writes, entity_id = await lwz_fan_setup(ControllerModel.LWZ, 4)
    assert hass.states.get(entity_id).state == "auto"
    assert hass.states.get(entity_id).attributes["preset_mode"] == "eco"

    await hass.services.async_call(
        "climate", "turn_on", {"entity_id": entity_id}, blocking=True
    )

    assert writes == []
    assert unit.holding[1000] == 4
    assert hass.states.get(entity_id).attributes["preset_mode"] == "eco"


async def test_set_temperature_applies_the_mode_it_is_given(hass, lwz_fan_setup):
    """A mode passed along with the temperature decides which setpoint is written."""
    _unit, writes, entity_id = await lwz_fan_setup(ControllerModel.LWZ, 4)

    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": entity_id, "temperature": 22, "hvac_mode": "auto"},
        blocking=True,
    )

    assert [(w.register_type, w.address, w.values) for w in writes] == [
        ("holding", 1000, [11]),
        ("holding", 1001, [220]),
    ]
