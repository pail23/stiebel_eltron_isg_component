"""Button platform for stiebel_eltron_isg."""

from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import RESET_HEATPUMP, SCAN_REGISTERS
from .coordinator import StiebelEltronConfigEntry, StiebelEltronDataCoordinator
from .entity import StiebelEltronISGEntity
from .scan import ScanMode
from .services import async_scan_entry

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class StiebelEltronISGButtonDescription(ButtonEntityDescription):
    """Stiebel Eltron ISG button description."""

    press_action: Callable[
        [StiebelEltronDataCoordinator, StiebelEltronConfigEntry],
        Coroutine[Any, Any, Any],
    ]


BUTTONS = [
    StiebelEltronISGButtonDescription(
        key=RESET_HEATPUMP,
        translation_key=RESET_HEATPUMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        press_action=lambda coordinator, _entry: coordinator.async_reset_heatpump(),
    ),
    # Debugging aid: the result is part of the diagnostics download.
    StiebelEltronISGButtonDescription(
        key=SCAN_REGISTERS,
        translation_key=SCAN_REGISTERS,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        press_action=lambda _coordinator, entry: async_scan_entry(entry, ScanMode.FULL),
    ),
]


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: StiebelEltronConfigEntry,
    async_add_devices: AddEntitiesCallback,
) -> None:
    """Set up the button platform."""
    coordinator = entry.runtime_data.modbus
    if coordinator is None:
        # Controls need Modbus; the web interface only reads.
        return

    async_add_devices(
        StiebelEltronISGButtonEntity(coordinator, entry, description)
        for description in BUTTONS
    )


class StiebelEltronISGButtonEntity(StiebelEltronISGEntity, ButtonEntity):
    """stiebel_eltron_isg button class."""

    entity_description: StiebelEltronISGButtonDescription

    def __init__(
        self,
        coordinator: StiebelEltronDataCoordinator,
        config_entry: StiebelEltronConfigEntry,
        description: StiebelEltronISGButtonDescription,
    ) -> None:
        """Initialize the button."""
        self.entity_description = description
        super().__init__(coordinator, config_entry)

    async def async_press(self) -> None:
        """Trigger the button action."""
        await self.entity_description.press_action(self.coordinator, self.config_entry)

    @property
    def available(self) -> bool:
        """Follow connectivity without requiring a data field like other entities."""
        return self.coordinator.last_update_success
