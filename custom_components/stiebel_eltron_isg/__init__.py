"""Custom integration to integrate stiebel_eltron_isg with Home Assistant.

For more details about this integration, please refer to
https://github.com/pail23/stiebel_eltron_isg
"""

import logging

from homeassistant.components.modbus import async_get_unit
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryError,
    ConfigEntryNotReady,
    HomeAssistantError,
)
from homeassistant.helpers import (
    config_validation as cv,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.typing import ConfigType
from modbus_connection import ModbusTcpParams
from pystiebeleltron import (
    StiebelEltronModbusError,
    UnknownControllerModelError,
    get_controller_model,
)

from .const import (
    CONF_USE_HTTP,
    CONF_USE_MODBUS,
    DEFAULT_PORT,
    DOMAIN,
    MODBUS_RETRY_DELAY,
    UNIT_ID,
)
from .coordinator import (
    CONTROLLER_FAMILIES,
    StiebelEltronConfigEntry,
    StiebelEltronDataCoordinator,
    StiebelEltronRuntimeData,
    create_api,
)
from .http.coordinator import HttpRuntime, StiebelEltronHttpCoordinator
from .migration import (
    async_migrate_device_identifier,
    async_migrate_unique_ids,
    async_remove_legacy_circulation_pump_switch,
    async_remove_unsupported_wpmsystem_runtime_sensors,
    duplicate_entity_issue_id,
)
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

_PLATFORMS: list[Platform] = [
    Platform.BUTTON,
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SWITCH,
    Platform.SELECT,
    Platform.CLIMATE,
]

_ISSUE_TRACKER = "https://github.com/pail23/stiebel_eltron_isg_component/issues"


def _unsupported_controller_issue_id(entry: StiebelEltronConfigEntry) -> str:
    """Return the stable repair issue id for a config entry."""
    return f"unsupported_controller_{entry.entry_id}"


def _create_unsupported_controller_issue(
    hass: HomeAssistant,
    entry: StiebelEltronConfigEntry,
    model_id: object,
) -> None:
    """Tell the user how to handle a controller without integration support."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        _unsupported_controller_issue_id(entry),
        is_fixable=False,
        learn_more_url=_ISSUE_TRACKER,
        severity=ir.IssueSeverity.ERROR,
        translation_key="unsupported_controller",
        translation_placeholders={"model_id": str(model_id)},
    )


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions; setting up from YAML is not supported."""
    async_setup_services(hass)
    return True


def _modbus_retry_issue_id(entry: StiebelEltronConfigEntry) -> str:
    """Return the repair issue id for an entry running without its Modbus."""
    return f"modbus_unreachable_{entry.entry_id}"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: StiebelEltronConfigEntry,
) -> bool:
    """Set up this integration using UI.

    Modbus is read first; the web interface (HTTP) adds the values Modbus
    does not offer, and stands in alone on ISGs without Modbus.
    """
    use_modbus = entry.data.get(CONF_USE_MODBUS, True)
    use_http = entry.data.get(CONF_USE_HTTP, False)

    http: HttpRuntime | None = None
    if use_http:
        http = HttpRuntime(StiebelEltronHttpCoordinator.from_entry(hass, entry))

    modbus: StiebelEltronDataCoordinator | None = None
    if use_modbus:
        try:
            modbus = await _async_setup_modbus(hass, entry)
        except ConfigEntryNotReady:
            if http is None:
                raise
            # A temporary Modbus problem must not take the web values down
            # with it. Run on the web interface, then try Modbus again.
            _LOGGER.warning(
                "Modbus of %s is not reachable, reading the web interface only"
                " and trying again in %s seconds",
                entry.title,
                MODBUS_RETRY_DELAY,
                exc_info=True,
            )
            ir.async_create_issue(
                hass,
                DOMAIN,
                _modbus_retry_issue_id(entry),
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="modbus_unreachable",
                translation_placeholders={"title": entry.title},
            )
            entry.async_on_unload(
                async_call_later(
                    hass,
                    MODBUS_RETRY_DELAY,
                    lambda _now: hass.config_entries.async_schedule_reload(
                        entry.entry_id
                    ),
                )
            )
        else:
            ir.async_delete_issue(hass, DOMAIN, _modbus_retry_issue_id(entry))

    entry.runtime_data = StiebelEltronRuntimeData(modbus=modbus, http=http)

    if http is not None:
        if modbus is None:
            # Web only: nothing to show until the web interface answered.
            await http.coordinator.async_config_entry_first_refresh()
        else:
            if not er.async_entries_for_config_entry(
                er.async_get(hass), entry.entry_id
            ):
                # First start: the web interface decides which Modbus
                # entities start enabled, and the energy values are on the
                # slow pages, so the first read takes them too. The Modbus
                # entities wait for that answer; the setup does not.
                http.coordinator.client.defer_slow_pages(0)
            # Modbus works. Reading the web pages can take a minute on a busy
            # or remote ISG, so it does not hold up the start of Home
            # Assistant: the web entities follow with the first answer.
            entry.async_create_background_task(
                hass,
                http.coordinator.async_refresh(),
                f"{DOMAIN} first web refresh {entry.entry_id}",
            )

    await hass.config_entries.async_forward_entry_setups(entry, _PLATFORMS)

    return True


async def _async_setup_modbus(
    hass: HomeAssistant,
    entry: StiebelEltronConfigEntry,
) -> StiebelEltronDataCoordinator:
    """Connect to the Modbus of the ISG and read it once."""
    host = entry.data[CONF_HOST]
    port = entry.data.get(CONF_PORT, DEFAULT_PORT)

    try:
        unit = async_get_unit(
            hass,
            entry,
            ModbusTcpParams(host=host, port=port),
            UNIT_ID,
        )
    except HomeAssistantError as exception:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="modbus_setup_failed",
            translation_placeholders={"error": str(exception)},
        ) from exception

    try:
        model = await get_controller_model(unit)
    except StiebelEltronModbusError as exception:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="controller_read_failed",
            translation_placeholders={"error": str(exception)},
        ) from exception
    except UnknownControllerModelError as exception:
        # An unrecognised controller id is a permanent condition, not a
        # transient modbus glitch: fail cleanly instead of retrying forever.
        # Adding support requires a pystiebeleltron update, which reloads the
        # entry anyway.
        _create_unsupported_controller_issue(hass, entry, exception.model_id)
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="unsupported_controller",
            translation_placeholders={"model_id": str(exception.model_id)},
        ) from exception

    family = CONTROLLER_FAMILIES.get(model)
    if family is None:
        # The library knows the model, this integration does not yet.
        _create_unsupported_controller_issue(hass, entry, model.value)
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="unsupported_controller",
            translation_placeholders={"model_id": str(model.value)},
        )
    coordinator = StiebelEltronDataCoordinator(
        hass, entry, create_api(family, unit), model, host
    )

    # A library and integration update can add the model while this repair still
    # exists from an earlier setup attempt.
    ir.async_delete_issue(hass, DOMAIN, _unsupported_controller_issue_id(entry))

    # Both have to run before the platforms are set up, so that the entities are
    # added to the registry entries and the device that already carry their new
    # identifiers.
    async_migrate_device_identifier(hass, entry)
    # Before the unique id migration, so that an entity about to be deleted is
    # never planned, never counted as a duplicate, and never reported by the
    # Repair the migration raises for the duplicates it finds.
    async_remove_unsupported_wpmsystem_runtime_sensors(hass, entry, model)
    await async_migrate_unique_ids(hass, entry, model)
    async_remove_legacy_circulation_pump_switch(hass, entry, model)

    try:
        await coordinator.async_config_entry_first_refresh()
    except ConfigEntryNotReady as exception:
        # The coordinator wraps its first update failure without translation
        # metadata. Keep the cause chain and expose a translated setup reason.
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="initial_read_failed",
            translation_placeholders={"error": str(exception)},
        ) from exception
    return coordinator


async def async_unload_entry(
    hass: HomeAssistant,
    entry: StiebelEltronConfigEntry,
) -> bool:
    """Handle removal of an entry."""
    return await hass.config_entries.async_unload_platforms(entry, _PLATFORMS)


async def async_remove_entry(
    hass: HomeAssistant,
    entry: StiebelEltronConfigEntry,
) -> None:
    """Remove repairs that belong to a deleted config entry."""
    ir.async_delete_issue(hass, DOMAIN, _unsupported_controller_issue_id(entry))
    ir.async_delete_issue(hass, DOMAIN, duplicate_entity_issue_id(entry))
    ir.async_delete_issue(hass, DOMAIN, _modbus_retry_issue_id(entry))
