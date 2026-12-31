"""Config flow for the STIEBEL ELTRON integration."""

import asyncio
from dataclasses import dataclass
import logging
import re
import socket
from typing import Any, override

from homeassistant.components.modbus import async_get_temporary_unit
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult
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
from homeassistant.util.network import is_ip_address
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

RESOLVE_TIMEOUT = 5

_MAC_UNIQUE_ID = re.compile(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}")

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


def _has_mac_unique_id(entry: ConfigEntry) -> bool:
    """Return whether the entry is identified by the MAC address of its ISG.

    Manually configured entries have no unique ID. Entries created by older
    releases carry the host they were created with instead.
    """
    return entry.unique_id is not None and bool(
        _MAC_UNIQUE_ID.fullmatch(entry.unique_id)
    )


async def _resolve_host(hass: HomeAssistant, host: str) -> set[str]:
    """Return the IPv4 addresses a configured host name currently points to."""
    try:
        async with asyncio.timeout(RESOLVE_TIMEOUT):
            addresses = await hass.loop.getaddrinfo(
                host, None, family=socket.AF_INET, type=socket.SOCK_STREAM
            )
    except OSError, ValueError:
        _LOGGER.debug("Cannot resolve the configured host", exc_info=True)
        return set()
    return {str(sockaddr[0]) for *_, sockaddr in addresses}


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
                entry.data.get(CONF_HOST, "").lower() == host.lower()
                and entry.data.get(CONF_PORT, DEFAULT_PORT) == port
            ):
                raise AbortFlow("already_configured")

    async def _async_addresses_of_entries_at(
        self, ip: str
    ) -> list[tuple[ConfigEntry, set[str]]]:
        """Return the entries whose host is or resolves to the address.

        Each entry comes with all addresses its host stands for.
        """
        resolved: dict[str, set[str]] = {}

        def current_hosts() -> dict[ConfigEntry, str]:
            return {
                entry: host
                for entry in self._async_current_entries(include_ignore=False)
                if (host := entry.data.get(CONF_HOST))
            }

        # Entries may be added or changed while waiting for the resolver.
        while pending := set(current_hosts().values()) - resolved.keys():
            for host in pending:
                resolved[host] = (
                    {host}
                    if is_ip_address(host)
                    else await _resolve_host(self.hass, host)
                )
        return [
            (entry, resolved[host])
            for entry, host in current_hosts().items()
            if ip in resolved[host]
        ]

    @override
    async def async_step_dhcp(
        self, discovery_info: DhcpServiceInfo
    ) -> ConfigFlowResult:
        """Handle DHCP discovery."""
        mac = format_mac(discovery_info.macaddress)
        known_entry = await self.async_set_unique_id(mac)
        # A host name keeps pointing to the ISG, so only replace an address.
        track_ip = known_entry is not None and is_ip_address(
            known_entry.data.get(CONF_HOST, "")
        )
        self._abort_if_unique_id_configured(
            updates={CONF_HOST: discovery_info.ip} if track_ip else None
        )

        # An entry that is not identified by a MAC yet adopts it, so a later IP
        # change is tracked instead of creating a second entry. Leave it alone
        # when it is unclear which ISG the entry uses.
        if matches := await self._async_addresses_of_entries_at(discovery_info.ip):
            entry, addresses = matches[0]
            if (
                len(matches) == 1
                and len(addresses) == 1
                and not _has_mac_unique_id(entry)
            ):
                self.hass.config_entries.async_update_entry(entry, unique_id=mac)
            return self.async_abort(reason="already_configured")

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
            # The ISG may have been added manually while this step was open. Do
            # not adopt the MAC here: the address may have changed hands since.
            self._abort_if_unique_id_configured()
            if await self._async_addresses_of_entries_at(self._discovered_host):
                return self.async_abort(reason="already_configured")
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
                # Another flow may have used the address during the check.
                self._abort_if_host_port_configured(
                    user_input[CONF_HOST], user_input[CONF_PORT]
                )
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
                # Another flow may have used the address during the check.
                self._abort_if_host_port_configured(
                    user_input[CONF_HOST], user_input[CONF_PORT]
                )
                # The MAC belongs to the ISG at the previous host. Keeping it
                # would let DHCP discovery move the entry back to that ISG.
                same_host = (
                    user_input[CONF_HOST].lower()
                    == config_entry.data.get(CONF_HOST, "").lower()
                )
                return self.async_update_reload_and_abort(
                    config_entry,
                    unique_id=config_entry.unique_id if same_host else None,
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
