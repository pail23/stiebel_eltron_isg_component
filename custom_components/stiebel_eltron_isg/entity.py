"""StiebelEltronISGEntity class."""

from collections.abc import Callable, Collection, Sequence
from dataclasses import is_dataclass, replace
from typing import Any, Protocol

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    ACTIVE_ERROR,
    CONF_USE_MODBUS,
    CONSUMED_HEATING,
    CONSUMED_HEATING_TOTAL,
    CONSUMED_WATER_HEATING,
    CONSUMED_WATER_HEATING_TODAY,
    CONSUMED_WATER_HEATING_TOTAL,
    COOLING_MODE,
    ERROR_STATUS,
    HIGH_PRESSURE,
    HIGH_PRESSURE_WP1,
    HIGH_PRESSURE_WP2,
    HOT_GAS_TEMPERATURE,
    HOT_GAS_TEMPERATURE_WP1,
    HOT_GAS_TEMPERATURE_WP2,
    IS_COOLING,
    IS_SUMMER_MODE,
    LOW_PRESSURE,
    LOW_PRESSURE_WP1,
    LOW_PRESSURE_WP2,
    NHZ_STAGES_RUNNING,
    PRODUCED_ELECTRICAL_BOOSTER_WATER_HEATING_TOTAL,
    PRODUCED_HEATING,
    PRODUCED_HEATING_TOTAL,
    PRODUCED_WATER_HEATING,
    PRODUCED_WATER_HEATING_TODAY,
    PRODUCED_WATER_HEATING_TOTAL,
    SINGLE_HEAT_PUMP_DUPLICATES,
    TARGET_TEMPERATURE_COOLING_CIRCUIT_1_HK1,
)
from .coordinator import StiebelEltronConfigEntry, StiebelEltronDataCoordinator
from .value_sources import WEB_PREFERRED_MODBUS_KEYS, web_shown_modbus_keys

# Shown whether or not the web interface lists them.
_ALWAYS_ENABLED = frozenset({
    ACTIVE_ERROR,
    ERROR_STATUS,
    IS_SUMMER_MODE,
    NHZ_STAGES_RUNNING,
})

# Values that only tell something on an installation with that function.
_COOLING_KEYS = frozenset({
    COOLING_MODE,
    IS_COOLING,
    TARGET_TEMPERATURE_COOLING_CIRCUIT_1_HK1,
})
_DHW_KEYS = frozenset({
    CONSUMED_WATER_HEATING,
    CONSUMED_WATER_HEATING_TODAY,
    CONSUMED_WATER_HEATING_TODAY,
    CONSUMED_WATER_HEATING_TOTAL,
    PRODUCED_ELECTRICAL_BOOSTER_WATER_HEATING_TOTAL,
    PRODUCED_WATER_HEATING_TODAY,
    PRODUCED_ELECTRICAL_BOOSTER_WATER_HEATING_TOTAL,
    PRODUCED_WATER_HEATING,
    PRODUCED_WATER_HEATING_TODAY,
    PRODUCED_WATER_HEATING_TOTAL,
})

# Refrigerant circuit values not every web interface shows: enabled when the
# register holds a plausible value (bar, °C), since some controllers fill
# them with zero or a constant instead of a measurement.
_PRESSURE_RANGE = (0.5, 60.0)
_HOT_GAS_RANGE = (-30.0, 150.0)
_ENABLED_WHEN_PLAUSIBLE: dict[str, tuple[float, float]] = {
    **dict.fromkeys(
        (
            HIGH_PRESSURE,
            HIGH_PRESSURE_WP1,
            HIGH_PRESSURE_WP2,
            LOW_PRESSURE,
            LOW_PRESSURE_WP1,
            LOW_PRESSURE_WP2,
        ),
        _PRESSURE_RANGE,
    ),
    **dict.fromkeys(
        (HOT_GAS_TEMPERATURE, HOT_GAS_TEMPERATURE_WP1, HOT_GAS_TEMPERATURE_WP2),
        _HOT_GAS_RANGE,
    ),
}

# Values the web pages show in another form: a key on the left that the web
# interface shows makes the key on the right count as shown too.
_SHOWN_AS = (
    # The energy dashboard counters add today's value to the total.
    (PRODUCED_HEATING_TOTAL, PRODUCED_HEATING),
    (PRODUCED_WATER_HEATING_TOTAL, PRODUCED_WATER_HEATING),
    (CONSUMED_HEATING_TOTAL, CONSUMED_HEATING),
    (CONSUMED_WATER_HEATING_TOTAL, CONSUMED_WATER_HEATING),
    # With one heat pump, the system value replaces the heat pump 1 value.
    *SINGLE_HEAT_PUMP_DUPLICATES.items(),
)


def _with_derived(shown: frozenset[str]) -> frozenset[str]:
    """Return the shown keys plus the keys the web shows in another form."""
    return shown | {derived for source, derived in _SHOWN_AS if source in shown}


def build_unique_id(entry: StiebelEltronConfigEntry, key: str) -> str:
    """Return the unique id of an entity of this config entry."""
    return f"{entry.entry_id}_{key}"


# Reads one value from the model-specific API client. The client type is
# erased to Any at this boundary, see StiebelEltronDataCoordinator.get_value.
type ValueAccessor = Callable[[Any], float | int | None]


class DescriptionWithRegister(Protocol):
    """An entity description that reads its value through an accessor."""

    @property
    def key(self) -> str:
        """Return the description key."""
        ...

    @property
    def modbus_register(self) -> ValueAccessor:
        """Return the accessor for the entity's value."""
        ...


class StiebelEltronISGEntity(CoordinatorEntity[StiebelEltronDataCoordinator]):
    """stiebel_eltron_isg entity base class."""

    _attr_has_entity_name = True
    modbus_register: ValueAccessor

    def __init__(
        self,
        coordinator: StiebelEltronDataCoordinator,
        config_entry: StiebelEltronConfigEntry,
    ):
        """Initialize the entity base class."""
        super().__init__(coordinator)
        self.config_entry = config_entry
        self._attr_device_info = coordinator.device_info

    @property
    def unique_id(self) -> str | None:
        """Return the unique id of the entity.

        Derived from the config entry, never from a display name: a name is
        allowed to change, and when it did in 2026.7 it orphaned every entity.
        """
        return build_unique_id(self.config_entry, self.entity_description.key)

    @property
    def available(self) -> bool:
        """Return True if entity is available.

        An entity is only available when the most recent coordinator update
        succeeded; otherwise a lost connection would keep reporting the last
        cached register value as if it were current.
        """
        return self.coordinator.last_update_success and self.coordinator.has_value(
            self.modbus_register
        )


@callback
def async_add_when_served[D: DescriptionWithRegister](
    entry: StiebelEltronConfigEntry,
    component: str,
    descriptions: Sequence[D],
    create_entity: Callable[[D], Entity],
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add entities of an optional library component once the unit serves it.

    The first refresh may not answer an optional block yet, for example while the
    controller is still starting, and the block can return valid values on a
    later poll. Deciding once during setup would then leave the entities out
    until the entry is reloaded, so the decision is repeated after every update
    until the entities were added. Nothing is listened for when the installed
    library does not have the component, because that cannot change.
    """
    coordinator = entry.runtime_data.modbus
    if coordinator is None or not coordinator.offers_component(component):
        return

    registers = [description.modbus_register for description in descriptions]
    remove_listener: Callable[[], None] | None = None

    @callback
    def _stop() -> None:
        nonlocal remove_listener
        if remove_listener is not None:
            remove_listener()
            remove_listener = None

    @callback
    def _add_if_served() -> None:
        if not coordinator.serves_component(component, registers):
            return
        _stop()
        async_add_entities([create_entity(description) for description in descriptions])

    if coordinator.serves_component(component, registers):
        async_add_entities([create_entity(description) for description in descriptions])
        return

    remove_listener = coordinator.async_add_listener(_add_if_served)
    entry.async_on_unload(_stop)


@callback
def async_add_when_valued[D: DescriptionWithRegister](  # noqa: C901, PLR0913
    hass: HomeAssistant,
    entry: StiebelEltronConfigEntry,
    descriptions: Sequence[D],
    create_entity: Callable[[D], Entity],
    async_add_entities: AddEntitiesCallback,
    *,
    always: Callable[[D], bool] = lambda _description: False,
    domain: str | None = None,
    keep: Collection[str] = (),
    web_decides: bool = False,
) -> None:
    """Add an entity once its register has held a value.

    Many registers are declared for a whole controller family but stay empty
    on a given installation (a WPE-I has no fancoil, no buffer, no system flow
    temperature). Those entities would only ever be unavailable, so a new
    installation gets them once a value arrives. Entities already in the
    registry are kept as they are, and ``always`` marks descriptions whose
    missing value is a state of its own.

    With ``domain`` given, disabled entities of that domain whose register is
    empty, or that this controller does not offer at all, are removed from the
    registry first; they come back on their own once a value arrives. Keys in
    ``keep`` are offered elsewhere and left alone.

    With ``web_decides``, a new entity whose value the web interface does not
    show is created disabled: the web interface lists what the installation
    really has, Modbus reads it, and the rest can be enabled when needed. New
    entities are then added once the web interface has answered.
    """
    coordinator = entry.runtime_data.modbus
    if coordinator is None:
        return
    for description in descriptions:
        coordinator.registers[description.key] = description.modbus_register
    if CONF_USE_MODBUS not in entry.data:
        # Entries from before the web interface keep every entity, as the
        # releases they were created with did.
        async_add_entities([create_entity(description) for description in descriptions])
        return
    registry = er.async_get(hass)
    if domain is not None and coordinator.last_update_success:
        _async_remove_empty_disabled(
            entry, domain, descriptions, coordinator=coordinator, keep=keep
        )
    known = {
        registry_entry.unique_id
        for registry_entry in er.async_entries_for_config_entry(
            registry, entry.entry_id
        )
    }

    def _create(description: D) -> Entity:
        description = _single_heat_pump_default(coordinator, description)
        if web_decides:
            description = _web_shown_default(entry, coordinator, description)
        return create_entity(_function_default(coordinator, description))

    http = entry.runtime_data.http if web_decides else None

    def _web_answered() -> bool:
        """Return True once the web interface can tell what it shows.

        A failed first read counts too: the entities are then added as if
        there were no web interface, rather than not at all.
        """
        return (
            http is None
            or http.coordinator.data is not None
            or http.coordinator.last_exception is not None
        )

    pending: list[D] = []
    ready: list[D] = []
    for description in descriptions:
        if (
            build_unique_id(entry, description.key) in known
            or _web_answered()
            and (
                always(description)
                or coordinator.has_value(description.modbus_register)
            )
        ):
            ready.append(description)
        else:
            pending.append(description)
    if ready:
        async_add_entities([_create(description) for description in ready])
    if not pending:
        return

    @callback
    def _add_valued() -> None:
        # New entities wait for the first web answer, which decides whether
        # they start enabled; the setup itself does not wait for it.
        if not coordinator.last_update_success or not _web_answered():
            return
        valued = [
            description
            for description in pending
            if always(description) or coordinator.has_value(description.modbus_register)
        ]
        if not valued:
            return
        for description in valued:
            pending.remove(description)
        async_add_entities([_create(description) for description in valued])
        if not pending:
            for remove in removers:
                remove()

    removers = [coordinator.async_add_listener(_add_valued)]
    if http is not None:
        removers.append(http.coordinator.async_add_listener(_add_valued))
    for remove in removers:
        entry.async_on_unload(remove)


def _single_heat_pump_default[D: DescriptionWithRegister](
    coordinator: StiebelEltronDataCoordinator, description: D
) -> D:
    """Return the description, created disabled where it repeats a system value.

    Only new registry entries follow ``entity_registry_enabled_default``; an
    entity someone enabled stays as it is.
    """
    system_key = SINGLE_HEAT_PUMP_DUPLICATES.get(description.key)
    if (
        system_key is None
        or coordinator.is_cascade
        or not coordinator.key_has_value(system_key)
        or not is_dataclass(description)
    ):
        return description
    return replace(description, entity_registry_enabled_default=False)


def _web_shown_default[D: DescriptionWithRegister](
    entry: StiebelEltronConfigEntry,
    coordinator: StiebelEltronDataCoordinator,
    description: D,
) -> D:
    """Return the description, enabled as far as the web interface shows it.

    A value the web pages do not show starts disabled. A day counter, opt-in
    on its own because its register is imprecise, starts enabled when the web
    interface shows it: the entity then shows the web value. Without web data
    nothing is judged and the description stays as it is.
    """
    http = entry.runtime_data.http
    if (
        http is None
        or description.key in _ALWAYS_ENABLED
        or not is_dataclass(description)
    ):
        return description
    shown = web_shown_modbus_keys(http.coordinator.data, coordinator.family.value)
    if shown is None:
        return description
    if not getattr(description, "entity_registry_enabled_default", True):
        if description.key in WEB_PREFERRED_MODBUS_KEYS and description.key in shown:
            return replace(description, entity_registry_enabled_default=True)
        return description
    if (
        description.key in _with_derived(shown)
        or _is_plausible(coordinator, description)
        or (description.key in _COOLING_KEYS and coordinator.can_cool)
    ):
        return description
    return replace(description, entity_registry_enabled_default=False)


def _function_default[D: DescriptionWithRegister](
    coordinator: StiebelEltronDataCoordinator, description: D
) -> D:
    """Return the description, created disabled if the plant lacks the function.

    Cooling values on a plant that cannot cool, and hot water counters on a
    plant without hot water, would only ever show off or zero.
    """
    if not is_dataclass(description):
        return description
    if (description.key in _COOLING_KEYS and not coordinator.can_cool) or (
        description.key in _DHW_KEYS and not coordinator.has_dhw
    ):
        return replace(description, entity_registry_enabled_default=False)
    return description


def _is_plausible(
    coordinator: StiebelEltronDataCoordinator, description: DescriptionWithRegister
) -> bool:
    """Return True if a value enabled when plausible holds one in its range."""
    if (limits := _ENABLED_WHEN_PLAUSIBLE.get(description.key)) is None:
        return False
    value = coordinator.get_value(description.modbus_register)
    if value is None or isinstance(value, bool):
        return False
    low, high = limits
    return low <= value <= high


def _async_remove_empty_disabled[D: DescriptionWithRegister](
    entry: StiebelEltronConfigEntry,
    domain: str,
    descriptions: Sequence[D],
    *,
    coordinator: StiebelEltronDataCoordinator,
    keep: Collection[str],
) -> None:
    """Remove disabled entities that hold nothing on this controller.

    Earlier releases created every entity of a controller family, and some
    created entities another family offers (the filter of an LWZ on a WPM).
    A disabled entity has no state worth keeping: if its register is empty or
    the controller does not offer it, the registry entry goes. Enabled entities
    are left alone, and nothing is removed while Modbus is not answering.
    """
    registry = er.async_get(coordinator.hass)
    offered = {
        build_unique_id(entry, description.key): description
        for description in descriptions
    }
    web_prefix = build_unique_id(entry, "http_")
    kept = {build_unique_id(entry, key) for key in keep}
    for registry_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        if (
            registry_entry.domain != domain
            or registry_entry.disabled_by is None
            or registry_entry.unique_id.startswith(web_prefix)
            or registry_entry.unique_id in kept
        ):
            continue
        description = offered.get(registry_entry.unique_id)
        if description is not None and coordinator.has_value(
            description.modbus_register
        ):
            continue
        registry.async_remove(registry_entry.entity_id)
