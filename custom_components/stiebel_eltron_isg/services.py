"""Actions of the Stiebel Eltron ISG integration."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from modbus_connection import ModbusError
import probatio

from .const import DOMAIN
from .coordinator import StiebelEltronConfigEntry
from .scan import ScanMode, async_scan_registers

SERVICE_SCAN_REGISTERS = "scan_registers"
ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_MODE = "mode"

SCAN_SCHEMA = probatio.Schema({
    probatio.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
    probatio.Optional(ATTR_MODE, default=ScanMode.KNOWN.value): probatio.In([
        mode.value for mode in ScanMode
    ]),
})


async def async_scan_entry(
    entry: StiebelEltronConfigEntry, mode: ScanMode = ScanMode.KNOWN
) -> dict[str, Any]:
    """Scan the registers of an entry and keep the result for the diagnostics."""
    runtime = entry.runtime_data
    if runtime.modbus is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="scan_no_modbus",
            translation_placeholders={"entry": entry.title},
        )
    web_data = runtime.http.coordinator.data if runtime.http is not None else None
    try:
        async with runtime.scan_lock:
            result = await async_scan_registers(runtime.modbus, web_data, mode)
    except ModbusError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="scan_failed",
            translation_placeholders={"error": str(err)},
        ) from err
    runtime.register_scan = result
    return result


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions of the integration."""

    async def _scan_registers(call: ServiceCall) -> ServiceResponse:
        entry_id: str = call.data[ATTR_CONFIG_ENTRY_ID]
        entry: StiebelEltronConfigEntry | None = hass.config_entries.async_get_entry(
            entry_id
        )
        if entry is None or entry.domain != DOMAIN:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="scan_not_loaded",
                translation_placeholders={"entry": entry_id},
            )
        if entry.state is not ConfigEntryState.LOADED:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="scan_not_loaded",
                translation_placeholders={"entry": entry.title},
            )
        result = await async_scan_entry(entry, ScanMode(call.data[ATTR_MODE]))
        return result if call.return_response else None

    hass.services.async_register(
        DOMAIN,
        SERVICE_SCAN_REGISTERS,
        _scan_registers,
        schema=SCAN_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
