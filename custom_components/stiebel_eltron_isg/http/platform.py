"""Entities for the values read from the ISG web interface.

Only values that Modbus does not provide get an entity here, see
``value_sources``. On ISGs without Modbus, every value of the web interface
does.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from ..const import ATTR_MANUFACTURER, DOMAIN
from ..coordinator import device_name
from ..entity import build_unique_id
from ..value_sources import ValuePair, modbus_pair
from .const import CREATE_KEYS_KEY, HW_VERSION_KEY, SW_VERSION_KEY
from .coordinator import HttpRuntime, StiebelEltronHttpCoordinator
from .isg_values import BINARY_SENSOR_DESCRIPTIONS, SENSOR_DESCRIPTIONS

if TYPE_CHECKING:
    from ..coordinator import StiebelEltronConfigEntry

# Platforms a paired Modbus value can live on.
MODBUS_PAIR_DOMAINS = ("sensor", "binary_sensor", "switch")
# States of a Modbus entity that does not get its value from this controller.
UNSERVED_STATES = (STATE_UNAVAILABLE, STATE_UNKNOWN)

# a drop of a total_increasing value by less than this is noise, not a reset
COUNTER_JITTER = 0.9


def http_unique_id(entry_id: str, key: str) -> str:
    """Return the unique id of a web interface entity.

    The ``http_`` part keeps it apart from a Modbus entity of the same key:
    both integrations used ``<entry id>_<key>`` and share key names such as
    ``compressor_starts`` or ``dew_point_temperature``.
    """
    return f"{entry_id}_http_{key}"


def modbus_family(entry: StiebelEltronConfigEntry) -> str | None:
    """Return the register family Modbus reads, None without Modbus."""
    modbus = entry.runtime_data.modbus
    return None if modbus is None else modbus.family.value


def paired_modbus_entities(
    hass: HomeAssistant, entry: StiebelEltronConfigEntry, pair: ValuePair
) -> list[tuple[str, str]]:
    """Return (Modbus key, entity id) of every existing entity reading a pair."""
    registry = er.async_get(hass)
    found = []
    for modbus_key in pair.modbus_keys:
        unique_id = build_unique_id(entry, modbus_key)
        for domain in MODBUS_PAIR_DOMAINS:
            if entity_id := registry.async_get_entity_id(domain, DOMAIN, unique_id):
                found.append((modbus_key, entity_id))
                break
    return found


class StiebelEltronHttpEntity(CoordinatorEntity[StiebelEltronHttpCoordinator]):
    """One value of the web interface."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: StiebelEltronHttpCoordinator,
        entry: StiebelEltronConfigEntry,
        description: EntityDescription,
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = http_unique_id(entry.entry_id, description.key)
        # The same device as the Modbus entities. The MAC address is left out
        # on purpose: the manufacturer identifies an installation by it.
        modbus = entry.runtime_data.modbus
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=device_name(entry, modbus.model if modbus is not None else None),
            manufacturer=ATTR_MANUFACTURER,
            sw_version=coordinator.device_data.get(SW_VERSION_KEY),
            hw_version=coordinator.device_data.get(HW_VERSION_KEY),
        )
        self._update_from_coordinator()

    @property
    def value_from_coordinator(self) -> Any:
        """Return this entity's current value, None if the ISG hides it."""
        return (self.coordinator.data or {}).get(self.entity_description.key)

    def _update_from_coordinator(self) -> None:
        """Take over the value of the latest update."""
        raise NotImplementedError

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self._update_from_coordinator()
        super()._handle_coordinator_update()


class StiebelEltronHttpSensor(StiebelEltronHttpEntity, SensorEntity):
    """A value of the web interface."""

    def _update_from_coordinator(self) -> None:
        """Take over the value, keeping daily counters monotonic."""
        new_value = self.value_from_coordinator
        old_value = getattr(self, "_attr_native_value", None)
        if (
            self.entity_description.state_class == SensorStateClass.TOTAL_INCREASING
            and isinstance(new_value, float)
            and isinstance(old_value, float)
            and old_value * COUNTER_JITTER < new_value < old_value
        ):
            # The ISG recomputes daily counters and they can dip by a few Wh;
            # a real reset at midnight drops far below this band.
            new_value = old_value
        self._attr_native_value = new_value


class StiebelEltronHttpBinarySensor(StiebelEltronHttpEntity, BinarySensorEntity):
    """An on/off item of an ISG status page."""

    def _update_from_coordinator(self) -> None:
        """Take over the on/off state."""
        self._attr_is_on = self.value_from_coordinator


class _SeenAdder:
    """Add the web entities of one platform once their value has been seen.

    What an ISG shows depends on model, controller and operating state, so an
    entity is created once its value was seen now, in an earlier run (it is in
    the entity registry) or later on.

    A value Modbus also reads is left to Modbus, unless this controller does
    not serve it there: the Modbus entity does not exist or has no value. That
    is only known once the Modbus entities have been added, so these values
    are decided from the first web update after setup on.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: StiebelEltronConfigEntry,
        http: HttpRuntime,
        async_add_entities: AddEntitiesCallback,
        factory: Callable[..., StiebelEltronHttpEntity],
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._coordinator = http.coordinator
        self._async_add_entities = async_add_entities
        self._factory = factory
        self._registry = er.async_get(hass)
        self._known = {
            entity.unique_id
            for entity in er.async_entries_for_config_entry(
                self._registry, entry.entry_id
            )
        }
        self._family = modbus_family(entry)
        self._pending: dict[str, EntityDescription] = {}
        # Paired values added as web stand-ins; checked again on every update,
        # as the Modbus side may only start serving them later (a switch that
        # shows the web state, a register that fills after a restart of the
        # controller).
        self._stand_ins: dict[str, EntityDescription] = {}
        self.is_seen: Callable[[Any], bool] = lambda value: value is not None
        self.always_seen: Callable[[Any, dict[str, Any]], bool] = lambda *_: False

    def start(self, descriptions: Iterable[EntityDescription]) -> None:
        """Add what is seen now and follow the web interface for the rest."""
        self._pending = {description.key: description for description in descriptions}
        self._async_add(initial=True)
        self._entry.async_on_unload(
            self._coordinator.async_add_listener(self._async_add)
        )

    def _modbus_serves(self, key: str) -> bool:
        """Return True if the paired Modbus entity exists and has a value."""
        if (pair := modbus_pair(key, self._family)) is None:
            return False
        if (modbus := self._entry.runtime_data.modbus) is None:
            return False
        if not modbus.last_update_success:
            # A Modbus outage says nothing about what the controller serves:
            # decide on a later update instead of adding a duplicate for good.
            return True
        if any(modbus.key_has_value(modbus_key) for modbus_key in pair.modbus_keys):
            # The register holds the value: the Modbus entity exists or is
            # about to be added, even if it has no state yet.
            return True
        for _modbus_key, entity_id in paired_modbus_entities(
            self._hass, self._entry, pair
        ):
            registry_entry = self._registry.async_get(entity_id)
            if registry_entry is not None and registry_entry.disabled_by:
                # A disabled entity has no state; its register is empty (or no
                # platform declared it), checked above: not served, whoever
                # disabled the entity.
                continue
            state = self._hass.states.get(entity_id)
            if state is not None and state.state not in UNSERVED_STATES:
                return True
        return False

    @callback
    def _async_remove_duplicate(self, unique_id: str) -> None:
        for domain in ("sensor", "binary_sensor"):
            if entity_id := self._registry.async_get_entity_id(
                domain, DOMAIN, unique_id
            ):
                self._registry.async_remove(entity_id)
        self._known.discard(unique_id)

    @callback
    def _async_recheck_stand_ins(self) -> None:
        for key, description in list(self._stand_ins.items()):
            if self._modbus_serves(key):
                self._async_remove_duplicate(http_unique_id(self._entry.entry_id, key))
                del self._stand_ins[key]
                self._pending[key] = description

    def _left_to_modbus(self, key: str, unique_id: str, *, initial: bool) -> bool:
        """Return True if Modbus reads the value, or may once it is known."""
        if modbus_pair(key, self._family) is None:
            return False
        if initial:
            return True
        if not self._modbus_serves(key):
            return False
        if unique_id in self._known:
            # A web stand-in from an earlier release or a wrong pair: Modbus
            # reads the value, drop the duplicate.
            self._async_remove_duplicate(unique_id)
            del self._pending[key]
        return True

    @callback
    def _async_add(self, *, initial: bool = False) -> None:
        data = self._coordinator.data or {}
        if not initial:
            self._async_recheck_stand_ins()
        new_entities = []
        for key, description in list(self._pending.items()):
            unique_id = http_unique_id(self._entry.entry_id, key)
            if self._left_to_modbus(key, unique_id, initial=initial):
                continue
            value = data.get(key)
            if not (
                self.is_seen(value)
                or (value is not None and self.always_seen(description, data))
                or unique_id in self._known
            ):
                continue
            del self._pending[key]
            if modbus_pair(key, self._family) is not None:
                self._stand_ins[key] = description
            new_entities.append(
                self._factory(self._coordinator, self._entry, description)
            )
        if new_entities:
            self._async_add_entities(new_entities)


@callback
def async_add_http_sensors(
    hass: HomeAssistant,
    entry: StiebelEltronConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the sensors of the web interface."""
    if (http := entry.runtime_data.http) is not None:
        _SeenAdder(
            hass, entry, http, async_add_entities, StiebelEltronHttpSensor
        ).start(SENSOR_DESCRIPTIONS)


@callback
def async_add_http_binary_sensors(
    hass: HomeAssistant,
    entry: StiebelEltronConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the status items of the web interface."""
    if (http := entry.runtime_data.http) is None:
        return
    adder = _SeenAdder(
        hass, entry, http, async_add_entities, StiebelEltronHttpBinarySensor
    )
    # status pages list "on" items only: an item that was never on (e.g.
    # defrost on a brine heat pump) may not exist on this model at all
    adder.is_seen = lambda value: value is True
    adder.always_seen = lambda description, data: (
        description.always_create or description.key in data.get(CREATE_KEYS_KEY, ())
    )
    adder.start(BINARY_SENSOR_DESCRIPTIONS)
