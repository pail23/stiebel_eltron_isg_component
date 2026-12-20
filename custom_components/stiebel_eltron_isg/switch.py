"""Switch platform for stiebel_eltron_isg."""

from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.components.switch.const import SwitchDeviceClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import SG_READY_ACTIVE, SG_READY_INPUT_1, SG_READY_INPUT_2
from .coordinator import StiebelEltronConfigEntry, StiebelEltronDataCoordinator
from .entity import StiebelEltronISGEntity, ValueAccessor

PARALLEL_UPDATES = 1

# Web interface keys that report the same state as these switches.
_WEB_READ_BACK = frozenset({SG_READY_INPUT_1, SG_READY_INPUT_2})


@dataclass(frozen=True, kw_only=True)
class StiebelEltronSwitchEntityDescription(SwitchEntityDescription):
    """Entity description for stiebel eltron with modbus register."""

    modbus_register: ValueAccessor
    write_component: str
    write_field: str


SWITCH_TYPES = [
    StiebelEltronSwitchEntityDescription(
        key=SG_READY_ACTIVE,
        translation_key=SG_READY_ACTIVE,
        device_class=SwitchDeviceClass.SWITCH,
        modbus_register=lambda api: (
            api.energy_management_settings.switch_sg_ready_on_and_off
        ),
        write_component="energy_management_settings",
        write_field="switch_sg_ready_on_and_off",
    ),
    StiebelEltronSwitchEntityDescription(
        key=SG_READY_INPUT_1,
        translation_key=SG_READY_INPUT_1,
        device_class=SwitchDeviceClass.SWITCH,
        modbus_register=lambda api: api.energy_management_settings.sg_ready_input_1,
        write_component="energy_management_settings",
        write_field="sg_ready_input_1",
    ),
    StiebelEltronSwitchEntityDescription(
        key=SG_READY_INPUT_2,
        translation_key=SG_READY_INPUT_2,
        device_class=SwitchDeviceClass.SWITCH,
        modbus_register=lambda api: api.energy_management_settings.sg_ready_input_2,
        write_component="energy_management_settings",
        write_field="sg_ready_input_2",
    ),
]


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: StiebelEltronConfigEntry,
    async_add_devices: AddEntitiesCallback,
) -> None:
    """Set up the switch platform."""
    coordinator = entry.runtime_data.modbus
    if coordinator is None:
        # Controls need Modbus; the web interface only reads.
        return

    entities = [
        StiebelEltronISGSwitch(
            coordinator,
            entry,
            description,
        )
        for description in SWITCH_TYPES
    ]

    async_add_devices(entities)


class StiebelEltronISGSwitch(StiebelEltronISGEntity, SwitchEntity):
    """stiebel_eltron_isg switch class."""

    def __init__(
        self,
        coordinator: StiebelEltronDataCoordinator,
        config_entry: StiebelEltronConfigEntry,
        description: StiebelEltronSwitchEntityDescription,
    ):
        """Initialize the switch."""
        self.entity_description = description
        super().__init__(coordinator, config_entry)
        self.modbus_register = description.modbus_register
        self.write_component = description.write_component
        self.write_field = description.write_field

    async def async_added_to_hass(self) -> None:
        """Follow the web interface too, which may know the input state."""
        await super().async_added_to_hass()
        if (
            self.entity_description.key in _WEB_READ_BACK
            and (http := self.config_entry.runtime_data.http) is not None
        ):
            self.async_on_remove(
                http.coordinator.async_add_listener(self.async_write_ha_state)
            )

    def _web_state(self) -> bool | None:
        """Return the state the web interface shows for an SG Ready input."""
        key = self.entity_description.key
        if (
            key not in _WEB_READ_BACK
            or (http := self.config_entry.runtime_data.http) is None
        ):
            return None
        if not http.coordinator.last_update_success:
            # A stale "off" would make turn_off skip its write.
            return None
        value = (http.coordinator.data or {}).get(key)
        return value if isinstance(value, bool) else None

    @property
    def is_on(self) -> bool | None:
        """Return the written state until the device confirmed it, else its own.

        None while neither is known: the SG Ready inputs stay operable without
        a read-back, and an unknown state must not be shown as off.
        """
        value = self.coordinator.pending_value(self.write_component, self.write_field)
        if value is None:
            value = self.coordinator.get_value(self.modbus_register)
        if value is None:
            # Some controllers answer these holding registers with the
            # unavailable marker until they are written; the web interface
            # still shows the input state.
            return self._web_state()
        return value != 0

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the switch on."""
        await self._async_set_state(1)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the device off."""
        await self._async_set_state(0)

    async def _async_set_state(self, value: int) -> None:
        """Write a changed switch state.

        The comparison includes a state written moments ago: a read-back right
        after a write still shows the old state, and comparing with that would
        drop the command that reverses the write.
        """
        async with self.coordinator.write_lock:
            current = self.is_on
            if current is not None and current == bool(value):
                return

            await self.coordinator.write_component_value(
                self.write_component,
                self.write_field,
                value,
            )

    @property
    def available(self) -> bool:
        """Return True if entity is available."""
        if self.entity_description.key in (SG_READY_INPUT_1, SG_READY_INPUT_2):
            # These writable switches stay operable even when the device does
            # not report a read-back value, but must still go unavailable when
            # the coordinator can no longer reach the device.
            return self.coordinator.last_update_success
        return super().available
