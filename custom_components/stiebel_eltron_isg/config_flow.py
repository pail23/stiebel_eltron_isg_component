"""Config flow for the STIEBEL ELTRON integration."""

from collections.abc import Mapping
from dataclasses import dataclass
import logging
from typing import Any, override

from homeassistant.components.modbus import async_get_temporary_unit
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import (
    CONF_HOST,
    CONF_NAME,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from modbus_connection import ModbusError, ModbusTcpParams
import probatio
from pystiebeleltron import (
    StiebelEltronModbusError,
    UnknownControllerModelError,
    get_controller_model,
)

from .const import (
    CONF_USE_HTTP,
    CONF_USE_MODBUS,
    DEFAULT_PORT,
    DEFAULT_TITLE,
    DOMAIN,
    UNIT_ID,
)
from .coordinator import CONTROLLER_FAMILIES
from .http.coordinator import create_scraping_client
from .http.scraper import (
    StiebelEltronScrapingClientAuthenticationError,
    StiebelEltronScrapingClientCommunicationError,
    StiebelEltronScrapingClientError,
)

_LOGGER = logging.getLogger(__name__)

_CONNECTION_FIELDS = {
    probatio.Required(CONF_PORT, default=DEFAULT_PORT): probatio.All(
        NumberSelector(
            NumberSelectorConfig(min=1, max=65535, mode=NumberSelectorMode.BOX)
        ),
        probatio.Coerce(int),
    ),
    # Only needed if the ISG web interface asks for a login.
    probatio.Optional(CONF_USERNAME): TextSelector(),
    probatio.Optional(CONF_PASSWORD): TextSelector(
        TextSelectorConfig(type=TextSelectorType.PASSWORD)
    ),
}
STEP_USER_DATA_SCHEMA = probatio.Schema({
    probatio.Required(CONF_HOST): TextSelector(),
    # Names the device and so the entity ids, e.g. "ISG" -> sensor.isg_...
    probatio.Optional(CONF_NAME, default=DEFAULT_TITLE): TextSelector(),
    **_CONNECTION_FIELDS,
})
# The name only names a new entry; an existing one is renamed in its menu.
STEP_RECONFIGURE_DATA_SCHEMA = probatio.Schema({
    probatio.Required(CONF_HOST): TextSelector(),
    **_CONNECTION_FIELDS,
})

STEP_LOGIN_DATA_SCHEMA = probatio.Schema({
    probatio.Optional(CONF_USERNAME): TextSelector(),
    probatio.Optional(CONF_PASSWORD): TextSelector(
        TextSelectorConfig(type=TextSelectorType.PASSWORD)
    ),
})


def _strip_host(user_input: dict[str, Any]) -> dict[str, Any]:
    """Return the form input with whitespace around the host removed.

    A space pasted along with the address would make the connection fail, or
    end up in the entry and in the duplicate check.
    """
    return {**user_input, CONF_HOST: user_input[CONF_HOST].strip()}


def _with_stored_password(
    user_input: dict[str, Any], stored: Mapping[str, Any]
) -> dict[str, Any]:
    """Return the form input with the stored password for an unchanged login.

    The reconfigure form does not show the password, so an empty password
    field with the same user name keeps the password stored in the entry.
    """
    username = user_input.get(CONF_USERNAME) or None
    if (
        username is not None
        and not user_input.get(CONF_PASSWORD)
        and username == stored.get(CONF_USERNAME)
        and stored.get(CONF_PASSWORD)
    ):
        return {**user_input, CONF_PASSWORD: stored[CONF_PASSWORD]}
    return user_input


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


async def check_web_interface(
    hass: HomeAssistant,
    host: str,
    username: str | None,
    password: str | None,
) -> str | None:
    """Check that the ISG web interface answers; return an error key or None."""
    # The check runs outside an entry setup, so its session is closed here.
    client = create_scraping_client(hass, host, username, password, auto_cleanup=False)
    try:
        await client.async_test_connect()
        # The start page is shown without a login; a value page is not.
        await client.async_discover_pages()
    except StiebelEltronScrapingClientAuthenticationError:
        _LOGGER.debug("The ISG web interface rejected the login", exc_info=True)
        return "invalid_auth"
    except StiebelEltronScrapingClientCommunicationError:
        _LOGGER.debug("Cannot reach the ISG web interface", exc_info=True)
        return "cannot_connect"
    except StiebelEltronScrapingClientError:
        _LOGGER.debug("Not an ISG web interface", exc_info=True)
        return "cannot_connect"
    except Exception:
        _LOGGER.exception("Unexpected exception")
        return "unknown"
    finally:
        await client.async_close()
    return None


@dataclass(frozen=True)
class InterfaceCheckResult:
    """Which interfaces of an ISG answer, or why neither can be used."""

    data: dict[str, Any] | None = None
    error: str | None = None
    description_placeholders: dict[str, str] | None = None


async def check_interfaces(
    hass: HomeAssistant, user_input: Mapping[str, Any]
) -> InterfaceCheckResult:
    """Check Modbus and the web interface of an ISG.

    Modbus is preferred: it is the stable interface and the only one that can
    control the heat pump. The web interface adds the values Modbus does not
    offer, and stands in alone on ISGs without Modbus.
    """
    host = user_input[CONF_HOST]
    port = user_input.get(CONF_PORT, DEFAULT_PORT)
    username = user_input.get(CONF_USERNAME) or None
    password = user_input.get(CONF_PASSWORD) or None

    modbus = await check_controller_model(hass, host, port)
    web_error = await check_web_interface(hass, host, username, password)

    use_modbus = True
    if modbus.error is None:
        if web_error == "invalid_auth" and username is not None:
            # A login was given for the web interface and it is wrong.
            return InterfaceCheckResult(error="invalid_auth")
        use_http = web_error is None
    elif web_error == "invalid_auth":
        return InterfaceCheckResult(error="invalid_auth")
    elif web_error is None and modbus.error == "cannot_connect":
        # Modbus did not answer, which may only be for the moment: keep it
        # on. The setup reads the web interface meanwhile and tries Modbus
        # again, with a repair issue while it stays unreachable.
        _LOGGER.debug("Modbus did not answer, keeping it on next to the web")
        use_http = True
    elif web_error is None and modbus.error == "unsupported_controller":
        # The controller answers on Modbus, but this integration has no
        # register layout for it: only the web interface can be read.
        _LOGGER.debug("No register layout for this controller, using the web")
        use_modbus = False
        use_http = True
    else:
        return InterfaceCheckResult(
            error=modbus.error,
            description_placeholders=modbus.description_placeholders,
        )

    data: dict[str, Any] = {
        CONF_HOST: host,
        CONF_PORT: port,
        CONF_USE_MODBUS: use_modbus,
        CONF_USE_HTTP: use_http,
    }
    if use_http and username is not None:
        data[CONF_USERNAME] = username
        data[CONF_PASSWORD] = password or ""
    return InterfaceCheckResult(data=data)


class StiebelEltronConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for STIEBEL ELTRON."""

    VERSION = 1

    _discovered_host: str
    _discovered_data: dict[str, Any]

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

        check_result = await check_interfaces(
            self.hass, {CONF_HOST: discovery_info.ip, CONF_PORT: DEFAULT_PORT}
        )
        if check_result.data is None:
            return self.async_abort(
                reason=check_result.error or "unknown",
                description_placeholders=check_result.description_placeholders,
            )

        self._discovered_host = discovery_info.ip
        self._discovered_data = check_result.data
        self.context["title_placeholders"] = {CONF_HOST: discovery_info.ip}
        return await self.async_step_discovery_confirm()

    async def async_step_discovery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Allow the user to confirm adding the discovered device."""
        if user_input is not None:
            return self.async_create_entry(
                title=DEFAULT_TITLE, data=self._discovered_data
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
            check_result = await check_interfaces(self.hass, user_input)
            if check_result.data is None:
                errors["base"] = check_result.error or "unknown"
                description_placeholders = check_result.description_placeholders
            else:
                return self.async_create_entry(
                    title=(user_input.get(CONF_NAME) or "").strip() or DEFAULT_TITLE,
                    data=check_result.data,
                )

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
            check_input = _with_stored_password(user_input, config_entry.data)
            check_result = await check_interfaces(self.hass, check_input)
            if check_result.data is None:
                errors["base"] = check_result.error or "unknown"
                description_placeholders = check_result.description_placeholders
            else:
                # Replace, not update: a login removed from the form is gone.
                return self.async_update_reload_and_abort(
                    config_entry, data=check_result.data
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                STEP_RECONFIGURE_DATA_SCHEMA,
                # The password is never sent back to the form.
                {
                    key: value
                    for key, value in (user_input or config_entry.data).items()
                    if key != CONF_PASSWORD
                },
            ),
            errors=errors,
            description_placeholders=description_placeholders,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Ask for a new login when the web interface rejected the old one."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Check the new login of the web interface."""
        config_entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            username = user_input.get(CONF_USERNAME) or None
            password = user_input.get(CONF_PASSWORD) or None
            error = await check_web_interface(
                self.hass, config_entry.data[CONF_HOST], username, password
            )
            if error is None:
                data = {
                    key: value
                    for key, value in config_entry.data.items()
                    if key not in (CONF_USERNAME, CONF_PASSWORD)
                }
                if username is not None:
                    data[CONF_USERNAME] = username
                    data[CONF_PASSWORD] = password or ""
                return self.async_update_reload_and_abort(config_entry, data=data)
            errors["base"] = error

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(
                STEP_LOGIN_DATA_SCHEMA,
                {CONF_USERNAME: config_entry.data.get(CONF_USERNAME)},
            ),
            errors=errors,
            description_placeholders={CONF_HOST: config_entry.data[CONF_HOST]},
        )
