"""Config flow for the STIEBEL ELTRON integration."""

from dataclasses import dataclass
import logging
from typing import Any, override

from homeassistant.components.modbus import async_get_temporary_unit
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
)
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from modbus_connection import ModbusError, ModbusTcpParams
import probatio
from pystiebeleltron import (
    StiebelEltronModbusError,
    UnknownControllerModelError,
    get_controller_model,
)

from .const import CONTROLLER_IDS_NOT_READY, DEFAULT_PORT, DOMAIN, UNIT_ID
from .coordinator import CONTROLLER_FAMILIES

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = probatio.Schema({
    probatio.Required(CONF_HOST): TextSelector(),
    probatio.Required(CONF_PORT, default=DEFAULT_PORT): probatio.All(
        NumberSelector(
            NumberSelectorConfig(min=1, max=65535, mode=NumberSelectorMode.BOX)
        ),
        probatio.Coerce(int),
    ),
})


def _strip_host(user_input: dict[str, Any]) -> dict[str, Any]:
    """Return the form input with whitespace around the host removed.

    A space pasted along with the address would make the connection fail, or
    end up in the entry and in the duplicate check.
    """
    return {**user_input, CONF_HOST: user_input[CONF_HOST].strip()}


@dataclass(frozen=True)
class ControllerCheckResult:
    """Result of validating a controller during a config flow."""

    error: str | None = None
    description_placeholders: dict[str, str] | None = None


async def check_controller_model(
    hass: HomeAssistant, host: str, port: int
) -> ControllerCheckResult:
    """Check if the controller model is valid."""
    try:
        async with async_get_temporary_unit(
            hass,
            ModbusTcpParams(host=host, port=port),
            UNIT_ID,
        ) as unit:
            model = await get_controller_model(unit)
    except UnknownControllerModelError as exception:
        if exception.model_id in CONTROLLER_IDS_NOT_READY:
            _LOGGER.debug("No controller model reported yet (%s)", exception.model_id)
            return ControllerCheckResult(
                "controller_not_ready",
                {"model_id": str(exception.model_id)},
            )
        _LOGGER.debug("Unsupported controller model %s", exception.model_id)
        return ControllerCheckResult(
            "unsupported_controller",
            {"model_id": str(exception.model_id)},
        )
    except HomeAssistantError:
        _LOGGER.debug(
            "Conflicting Home Assistant Modbus connection settings", exc_info=True
        )
        return ControllerCheckResult("link_conflict")
    except (
        StiebelEltronModbusError,
        ModbusError,
    ):
        _LOGGER.debug("Cannot connect to Stiebel Eltron device", exc_info=True)
        return ControllerCheckResult("cannot_connect")
    except Exception:
        _LOGGER.exception("Unexpected exception")
        return ControllerCheckResult("unknown")
    if model not in CONTROLLER_FAMILIES:
        # The library knows the model, this integration does not yet. Setup
        # would refuse it, so do not create an entry that cannot load.
        _LOGGER.debug("Controller model %s has no register layout", model)
        return ControllerCheckResult(
            "unsupported_controller",
            {"model_id": str(model.value)},
        )
    return ControllerCheckResult()


class StiebelEltronConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for STIEBEL ELTRON."""

    VERSION = 1

    _discovered_host: str

    def _abort_if_host_port_configured(self, host: str, port: int) -> None:
        """Abort if another entry uses this host and port.

        Entries stored without a port use the default port, so compare the
        effective port. The entry being reconfigured is excluded.
        """
        for entry in self._async_current_entries(include_ignore=False):
            if entry.entry_id == self.context.get("entry_id"):
                continue
            if (
                entry.data.get(CONF_HOST) == host
                and entry.data.get(CONF_PORT, DEFAULT_PORT) == port
            ):
                raise AbortFlow("already_configured")

    @override
    async def async_step_dhcp(
        self, discovery_info: DhcpServiceInfo
    ) -> ConfigFlowResult:
        """Handle DHCP discovery."""
        mac = format_mac(discovery_info.macaddress)
        await self.async_set_unique_id(mac)
        self._abort_if_unique_id_configured(updates={CONF_HOST: discovery_info.ip})

        # Manually configured entries have no unique ID. Adopt the MAC so a
        # later IP change is tracked instead of creating a second entry.
        host_matches = [
            entry
            for entry in self._async_current_entries(include_ignore=False)
            if entry.data.get(CONF_HOST) == discovery_info.ip
        ]
        if len(host_matches) == 1 and host_matches[0].unique_id is None:
            self.hass.config_entries.async_update_entry(host_matches[0], unique_id=mac)
        self._async_abort_entries_match({CONF_HOST: discovery_info.ip})

        check_result = await check_controller_model(
            self.hass, discovery_info.ip, DEFAULT_PORT
        )
        if check_result.error is not None:
            return self.async_abort(
                reason=check_result.error,
                description_placeholders=check_result.description_placeholders,
            )

        self._discovered_host = discovery_info.ip
        self.context["title_placeholders"] = {CONF_HOST: discovery_info.ip}
        return await self.async_step_discovery_confirm()

    async def async_step_discovery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Allow the user to confirm adding the discovered device."""
        if user_input is not None:
            return self.async_create_entry(
                title="Stiebel Eltron",
                data={CONF_HOST: self._discovered_host, CONF_PORT: DEFAULT_PORT},
            )

        self._set_confirm_only()
        return self.async_show_form(
            step_id="discovery_confirm",
            description_placeholders={CONF_HOST: self._discovered_host},
        )

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}
        description_placeholders: dict[str, str] | None = None
        if user_input is not None:
            user_input = _strip_host(user_input)
            self._abort_if_host_port_configured(
                user_input[CONF_HOST], user_input[CONF_PORT]
            )
            check_result = await check_controller_model(
                self.hass, user_input[CONF_HOST], user_input[CONF_PORT]
            )
            if check_result.error is not None:
                errors["base"] = check_result.error
                description_placeholders = check_result.description_placeholders
            else:
                return self.async_create_entry(title="Stiebel Eltron", data=user_input)

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                STEP_USER_DATA_SCHEMA, user_input
            ),
            errors=errors,
            description_placeholders=description_placeholders,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle a reconfiguration flow."""
        config_entry = self._get_reconfigure_entry()

        errors: dict[str, str] = {}
        description_placeholders: dict[str, str] | None = None
        if user_input is not None:
            user_input = _strip_host(user_input)
            self._abort_if_host_port_configured(
                user_input[CONF_HOST], user_input[CONF_PORT]
            )
            check_result = await check_controller_model(
                self.hass, user_input[CONF_HOST], user_input[CONF_PORT]
            )
            if check_result.error is not None:
                errors["base"] = check_result.error
                description_placeholders = check_result.description_placeholders
            else:
                return self.async_update_reload_and_abort(
                    config_entry,
                    data_updates={
                        CONF_HOST: user_input[CONF_HOST],
                        CONF_PORT: user_input[CONF_PORT],
                    },
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                STEP_USER_DATA_SCHEMA,
                user_input if user_input is not None else config_entry.data,
            ),
            errors=errors,
            description_placeholders=description_placeholders,
        )
