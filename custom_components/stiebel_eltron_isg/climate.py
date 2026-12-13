"""Climate platform for stiebel_eltron_isg."""

from dataclasses import dataclass
import math
from typing import Any

from homeassistant.components.climate import ClimateEntity, ClimateEntityDescription
from homeassistant.components.climate.const import (
    ATTR_HVAC_MODE,
    FAN_HIGH,
    FAN_LOW,
    FAN_MEDIUM,
    FAN_OFF,
    PRESET_COMFORT,
    PRESET_ECO,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from pystiebeleltron import ControllerModel

from .const import DOMAIN
from .coordinator import (
    ControllerFamily,
    StiebelEltronConfigEntry,
    StiebelEltronDataCoordinator,
)
from .entity import StiebelEltronISGEntity, ValueAccessor

PARALLEL_UPDATES = 1

CLIMATE_HK_1 = "climate_hk_1"
CLIMATE_HK_2 = "climate_hk_2"
CLIMATE_HK_3 = "climate_hk_3"
CLIMATE_HK_4 = "climate_hk_4"
CLIMATE_HK_5 = "climate_hk_5"

ECO_MODE = 4
MANUAL_MODE = 14

# SG Ready start-up recommendation: the controller heats the circuits to their SG
# Ready load temperatures instead of the comfort or eco temperature.
SG_READY_START_RECOMMENDATION = 3
# SG Ready maximum operation: the controller ignores the load temperatures and sets
# the room targets to their maximum; only the maximum flow temperature of a
# circuit limits it.
SG_READY_MAXIMUM_OPERATION = 4
# Value of the SG Ready buffer setting for a system without a buffer cylinder.
SG_READY_NO_BUFFER = 1
SG_READY_WRITE_COMPONENT = "extended_energy_management_settings"

WPM_TO_HA_HVAC = {
    1: HVACMode.AUTO,
    2: HVACMode.AUTO,
    3: HVACMode.AUTO,
    4: HVACMode.AUTO,
    5: HVACMode.OFF,
    0: HVACMode.AUTO,
}

PRESET_PROGRAM = "program"
PRESET_WATER_HEATING = "water_heating"
PRESET_EMERGENCY = "emergency"
PRESET_READY = "ready"
PRESET_MANUAL = "manual"
PRESET_AUTO = "auto"


WPM_TO_HA_PRESET = {
    1: PRESET_READY,
    2: PRESET_PROGRAM,
    3: PRESET_COMFORT,
    4: PRESET_ECO,
    5: PRESET_WATER_HEATING,
    0: PRESET_EMERGENCY,
}

# Every preset stands for exactly one raw mode, so these maps invert. The HVAC
# maps below do not: several raw modes share one HVAC mode.
HA_TO_WPM_PRESET = {preset: mode for mode, preset in WPM_TO_HA_PRESET.items()}

HA_TO_WPM_HVAC = {
    HVACMode.AUTO: 2,
    HVACMode.OFF: 5,
}

LWZ_TO_HA_HVAC = {
    11: HVACMode.AUTO,
    MANUAL_MODE: HVACMode.HEAT,
    1: HVACMode.AUTO,
    3: HVACMode.AUTO,
    4: HVACMode.AUTO,
    5: HVACMode.OFF,
    0: HVACMode.AUTO,
}

HA_TO_LWZ_HVAC = {
    HVACMode.AUTO: 11,
    HVACMode.OFF: 5,
    HVACMode.HEAT: MANUAL_MODE,
}

LWZ_TO_HA_PRESET = {
    1: PRESET_READY,
    3: PRESET_COMFORT,
    4: PRESET_ECO,
    5: PRESET_WATER_HEATING,
    11: PRESET_AUTO,
    MANUAL_MODE: PRESET_MANUAL,
    0: PRESET_EMERGENCY,
}

HA_TO_LWZ_PRESET = {preset: mode for mode, preset in LWZ_TO_HA_PRESET.items()}

_BASE_FEATURES = (
    ClimateEntityFeature.TARGET_TEMPERATURE
    | ClimateEntityFeature.PRESET_MODE
    | ClimateEntityFeature.TURN_OFF
    | ClimateEntityFeature.TURN_ON
)

LWZ_TO_HA_FAN = {0: FAN_OFF, 1: FAN_LOW, 2: FAN_MEDIUM, 3: FAN_HIGH}
HA_TO_LWZ_FAN = {k: i for i, k in LWZ_TO_HA_FAN.items()}


@dataclass(frozen=True, kw_only=True)
class StiebelEltronClimateEntityDescription(ClimateEntityDescription):
    """Entity description for stiebel eltron with modbus register."""

    # Room sensors are tried in order; the first one that reports is used.
    humidity_modbus_register: list[ValueAccessor]
    actual_temperature_register: list[ValueAccessor]
    eco_target_temp_register: ValueAccessor
    comfort_target_temp_register: ValueAccessor
    min_temp: float
    max_temp: float
    write_component: str = "system_parameters"
    eco_target_temp_write_field: str | None = None
    comfort_target_temp_write_field: str | None = None
    # In SG Ready states 3 and 4 the circuit's room target is its SG Ready load
    # temperature. Pairs of accessor and write field (of
    # extended_energy_management_settings), the first readable one applies.
    sg_ready_load_temp_registers: tuple[tuple[ValueAccessor, str], ...] = ()
    # The load temperature of HC 1 is the buffer temperature when a buffer
    # cylinder is configured, so it is a room target only without one.
    sg_ready_load_temp_requires_no_buffer: bool = False
    # The room target the controller reports for the circuit, shown in SG Ready
    # maximum operation (state 4), where it is not one of the settable values.
    sg_ready_room_target_register: ValueAccessor | None = None


def _circuit(
    key: str,
    eco_field: str,
    comfort_field: str,
    *,
    humidity: list[ValueAccessor],
    temperature: list[ValueAccessor],
    **kwargs: Any,
) -> StiebelEltronClimateEntityDescription:
    """Describe a heating circuit by its two setpoint fields and room sensors.

    The range is the one of the WPM controllers unless stated otherwise.
    """
    return StiebelEltronClimateEntityDescription(
        key=key,
        translation_key=key,
        humidity_modbus_register=humidity,
        actual_temperature_register=temperature,
        eco_target_temp_register=lambda api: getattr(api.system_parameters, eco_field),
        comfort_target_temp_register=lambda api: getattr(
            api.system_parameters, comfort_field
        ),
        eco_target_temp_write_field=eco_field,
        comfort_target_temp_write_field=comfort_field,
        **{"min_temp": 5, "max_temp": 30} | kwargs,
    )


def _room_circuit(
    circuit: int,
    key: str,
    *,
    humidity: tuple[ValueAccessor, ...] = (),
    temperature: tuple[ValueAccessor, ...] = (),
    **kwargs: Any,
) -> StiebelEltronClimateEntityDescription:
    """Describe a WPM heating circuit that has a room sensor slot of its own.

    ``humidity`` and ``temperature`` are tried after that slot.
    """
    index = circuit - 1
    return _circuit(
        key,
        f"eco_temperature_hk_{circuit}",
        f"comfort_temperature_hk_{circuit}",
        humidity=[
            lambda api: api.system_values.room_temperatures[index].relative_humidity,
            *humidity,
        ],
        temperature=[
            lambda api: api.system_values.room_temperatures[index].actual_temperature,
            *temperature,
        ],
        **kwargs,
    )


WPM_3I_CLIMATE_TYPES = [
    _circuit(
        CLIMATE_HK_1,
        "eco_temperature_hk_1",
        "comfort_temperature_hk_1",
        humidity=[lambda api: api.system_values.relative_humidity],
        temperature=[
            lambda api: api.system_values.actual_temperature_fe7,
            lambda api: api.system_values.actual_temperature_fek,
        ],
    ),
    # The WPM 3i API exposes no room temperature or humidity assigned to HK2.
    _circuit(
        CLIMATE_HK_2,
        "eco_temperature_hk_2",
        "comfort_temperature_hk_2",
        humidity=[],
        temperature=[],
    ),
]


def _load_temperature(field: str) -> tuple[ValueAccessor, str]:
    """Pair an SG Ready load temperature field with its accessor."""
    return (
        lambda api: getattr(api.extended_energy_management_settings, field),
        field,
    )


def _sg_ready_room_circuit(
    circuit: int,
    key: str,
    load_temperature_fields: tuple[str, ...],
    **kwargs: Any,
) -> StiebelEltronClimateEntityDescription:
    """Describe a WPM heating circuit that follows the SG Ready targets.

    ``load_temperature_fields`` are the circuit's SG Ready load temperatures,
    the first readable one applies.
    """
    index = circuit - 1
    return _room_circuit(
        circuit,
        key,
        sg_ready_load_temp_registers=tuple(
            _load_temperature(field) for field in load_temperature_fields
        ),
        sg_ready_room_target_register=lambda api: (
            api.system_values.room_temperatures[index].set_temperature
        ),
        **kwargs,
    )


WPM_CLIMATE_TYPES = [
    _sg_ready_room_circuit(
        1,
        CLIMATE_HK_1,
        ("load_temperature_hc1_2", "load_temperature_hc1"),
        sg_ready_load_temp_requires_no_buffer=True,
        humidity=(lambda api: api.system_values.relative_humidity,),
        temperature=(
            lambda api: api.system_values.actual_temperature_fe7,
            lambda api: api.system_values.actual_temperature_fek,
        ),
    ),
    _sg_ready_room_circuit(
        2, CLIMATE_HK_2, ("load_temperature_hc2_2", "load_temperature_hc2")
    ),
    _sg_ready_room_circuit(3, CLIMATE_HK_3, ("load_temperature_hc3",)),
]

# Heating circuits 4 and 5 need the WPE extension module. Only WPMsystem
# supports it, and the entities are registered disabled, like the circuits'
# sensors.
WPMSYSTEM_CLIMATE_TYPES = [
    *WPM_CLIMATE_TYPES,
    _room_circuit(4, CLIMATE_HK_4, entity_registry_enabled_default=False),
    _room_circuit(5, CLIMATE_HK_5, entity_registry_enabled_default=False),
]


LWZ_CLIMATE_TYPES = [
    _circuit(
        CLIMATE_HK_1,
        "room_temperature_night_hk1",
        "room_temperature_day_hk1",
        humidity=[lambda api: api.system_values.relative_humidity_hc1],
        temperature=[lambda api: api.system_values.actual_room_t_hc1],
        min_temp=10,
    ),
    _circuit(
        CLIMATE_HK_2,
        "room_temperature_night_hk2",
        "room_temperature_day_hk2",
        humidity=[lambda api: api.system_values.relative_humidity_hc2],
        temperature=[lambda api: api.system_values.actual_room_t_hc2],
        min_temp=10,
    ),
]


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: StiebelEltronConfigEntry,
    async_add_devices: AddEntitiesCallback,
) -> None:
    """Set up the climate platform."""
    coordinator = entry.runtime_data
    entities: list[StiebelEltronISGClimateEntity]
    if coordinator.family is ControllerFamily.LWZ:
        entities = [
            StiebelEltronLWZClimateEntity(coordinator, entry, description)
            for description in LWZ_CLIMATE_TYPES
        ]
    else:
        if coordinator.family is ControllerFamily.WPM_3I:
            descriptions = WPM_3I_CLIMATE_TYPES
        elif coordinator.model is ControllerModel.WPMsystem:
            descriptions = WPMSYSTEM_CLIMATE_TYPES
        else:
            descriptions = WPM_CLIMATE_TYPES
        entities = [
            StiebelEltronWPMClimateEntity(coordinator, entry, description)
            for description in descriptions
        ]

    async_add_devices(entities)


class StiebelEltronISGClimateEntity(StiebelEltronISGEntity, ClimateEntity):
    """stiebel_eltron_isg climate class."""

    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 0.1
    # The controller's raw operating modes and their Home Assistant names.
    # Several raw modes map to one HVAC mode, so the raw value is what gets
    # compared and written.
    _hvac_by_mode: dict[int, HVACMode]
    _mode_by_hvac: dict[HVACMode, int]
    _preset_by_mode: dict[int, str]
    _mode_by_preset: dict[str, int]
    sg_ready_load_temp_registers: tuple[tuple[ValueAccessor, str], ...] = ()
    sg_ready_load_temp_requires_no_buffer = False
    sg_ready_room_target_register: ValueAccessor | None = None
    # The raw modes in which the heat pump heats the rooms to a setpoint.
    _running_modes: frozenset[int]
    _attr_supported_features = _BASE_FEATURES

    def __init__(
        self,
        coordinator: StiebelEltronDataCoordinator,
        config_entry: StiebelEltronConfigEntry,
        description: StiebelEltronClimateEntityDescription,
    ) -> None:
        """Initialize the climate entity."""
        self.entity_description = description

        self._attr_min_temp = description.min_temp
        self._attr_max_temp = description.max_temp

        super().__init__(coordinator, config_entry)

        self.humidity_modbus_register = description.humidity_modbus_register
        self.actual_temperature_register = description.actual_temperature_register
        self.eco_target_temp_register = description.eco_target_temp_register
        self.comfort_target_temp_register = description.comfort_target_temp_register
        self.write_component = description.write_component
        self.eco_target_temp_write_field = description.eco_target_temp_write_field
        self.comfort_target_temp_write_field = (
            description.comfort_target_temp_write_field
        )
        self.sg_ready_load_temp_registers = description.sg_ready_load_temp_registers
        self.sg_ready_load_temp_requires_no_buffer = (
            description.sg_ready_load_temp_requires_no_buffer
        )
        self.sg_ready_room_target_register = description.sg_ready_room_target_register

    @property
    def available(self) -> bool:
        """Return True if entity is available.

        While the operating mode is unknown the entity stays available as long
        as a setpoint register answers: Home Assistant passes no service call
        to an unavailable entity, and changing the mode is the way out of that
        state.
        """
        if not self.coordinator.last_update_success:
            return False
        if self.operation_mode is None:
            return any(
                self._read_accessor(register) is not None
                for register in (
                    self.comfort_target_temp_register,
                    self.eco_target_temp_register,
                )
            )
        return self.native_target_temperature is not None

    @property
    def operation_mode(self) -> int | None:
        """Return the raw operating mode, or None while the device reports none.

        The unavailable marker must not be replaced by a real mode: 0 is the
        emergency mode, so a fallback to 0 would show and write as if the heat
        pump were in emergency operation.

        A mode written moments ago counts before the device confirmed it, so a
        setpoint that follows a mode change goes to the field of the new mode.
        """
        value = self._read_written_or_device(
            "operating_mode", lambda api: api.system_parameters.operating_mode
        )
        return int(value) if value is not None else None

    @property
    def current_humidity(self) -> float | None:
        """Return the current humidity.

        A reading of 0 is skipped as a sensor that is not there: unlike 0 °C,
        0 % relative humidity does not occur in a room. The reading is not
        truncated, so 45.9 % stays 45.9 %.
        """
        for accessor in self.humidity_modbus_register:
            value = self._read_accessor(accessor)
            if value == 0:
                continue
            if value is not None:
                return float(value)
        return None

    @property
    def native_current_temperature(self) -> float | None:
        """Return the current temperature.

        A sensor that reads exactly 0 only yields to a later one that reports
        something else: an unused sensor input may read 0 rather than the
        unavailable marker, but 0 °C is also a real room temperature, so it is
        reported when no other sensor has a reading.
        """
        zero: float | None = None
        for accessor in self.actual_temperature_register:
            value = self._read_accessor(accessor)
            if value == 0:
                zero = value
            elif value is not None:
                return value
        return zero

    @property
    def _sg_ready_state(self) -> int | None:
        """Return the SG Ready state if it changes the target of this circuit."""
        if not self.sg_ready_load_temp_registers:
            return None
        state = self._read_accessor(
            lambda api: api.energy_system_information.sg_ready_operating_state
        )
        if state not in (SG_READY_START_RECOMMENDATION, SG_READY_MAXIMUM_OPERATION):
            return None
        if self.sg_ready_load_temp_requires_no_buffer and (
            self._read_accessor(
                lambda api: api.extended_energy_management_settings.heating_buffer
            )
            != SG_READY_NO_BUFFER
        ):
            return None
        return int(state)

    @property
    def _sg_ready_maximum_operation(self) -> bool:
        """Return True while SG Ready maximum operation sets this circuit's target."""
        return self._sg_ready_state == SG_READY_MAXIMUM_OPERATION

    @property
    def _sg_ready_load_temp(self) -> tuple[ValueAccessor, str] | None:
        """Return accessor and field of the SG Ready load temperature in force.

        In SG Ready state 3 the controller heats the circuit to its load
        temperature instead of the comfort or eco target of the operating mode.
        """
        if self._sg_ready_state != SG_READY_START_RECOMMENDATION:
            return None
        for accessor, field in self.sg_ready_load_temp_registers:
            if self._read_accessor(accessor) is not None:
                return accessor, field
        return None

    @property
    def _target_temp_write_field(self) -> str | None:
        """Return the field the current target temperature is taken from.

        In SG Ready state 3 that is the load temperature. Otherwise None while
        the operating mode is unknown: without it there is no way to tell which
        of the two setpoints applies.
        """
        if (sg_ready := self._sg_ready_load_temp) is not None:
            return sg_ready[1]
        mode = self.operation_mode
        if mode is None:
            return None
        if mode == ECO_MODE:
            return self.eco_target_temp_write_field
        return self.comfort_target_temp_write_field

    @property
    def native_target_temperature(self) -> float | None:
        """Return the temperature we try to reach.

        A written target only holds for the field it was written to. Once the
        operating mode or the SG Ready state makes another field the target, it
        no longer applies, whoever changed that mode.
        """
        if self._sg_ready_maximum_operation:
            # The controller sets the room target to its maximum; show what it
            # reports, or that maximum when the circuit has no room target value.
            if self.sg_ready_room_target_register is not None:
                reported = self._read_accessor(self.sg_ready_room_target_register)
                if reported is not None:
                    return reported
            return self.max_temp
        if (sg_ready := self._sg_ready_load_temp) is not None:
            return self._read_written_or_device(
                sg_ready[1], sg_ready[0], SG_READY_WRITE_COMPONENT
            )
        mode = self.operation_mode
        if mode is None:
            return None
        if mode == ECO_MODE:
            return self._read_written_or_device(
                self.eco_target_temp_write_field, self.eco_target_temp_register
            )
        return self._read_written_or_device(
            self.comfort_target_temp_write_field, self.comfort_target_temp_register
        )

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set new target temperature.

        The service may pass a mode along. It is written first, so that the
        temperature goes to the setpoint this entity shows for that mode, not
        to the one of the mode left. Only eco has a setpoint of its own; every
        other mode, LWZ manual operation included, uses the comfort setpoint.

        While SG Ready heats to the load temperature, that load temperature is the
        target shown, so it is also the one changed. In SG Ready maximum operation
        no settable value is the target, so a change is refused.
        """
        if self._sg_ready_maximum_operation:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="sg_ready_maximum_operation",
            )
        value = kwargs[ATTR_TEMPERATURE]
        hvac_mode = kwargs.get(ATTR_HVAC_MODE)
        async with self.coordinator.write_lock:
            if hvac_mode is not None:
                await self._write_operating_mode_locked(
                    self._mode_by_hvac.get(hvac_mode)
                )
            # The field depends on the mode, which another entity may be
            # writing right now, so it is chosen under the same lock.
            field = self._target_temp_write_field
            if field is None:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="operating_mode_unknown",
                )
            current = self.native_target_temperature
            if current is not None and math.isclose(current, value, abs_tol=1e-9):
                return

            component = (
                SG_READY_WRITE_COMPONENT
                if self._sg_ready_load_temp is not None
                else None
            )
            await self._write_field(field, value, component)

    async def _async_write_operating_mode(self, new_mode: int | None) -> None:
        """Write a raw operating mode unless the controller already runs it.

        Several raw modes map to one Home Assistant mode, so the controller
        value is compared, not the mapped one.
        """
        async with self.coordinator.write_lock:
            await self._write_operating_mode_locked(new_mode)

    async def _write_operating_mode_locked(self, new_mode: int | None) -> None:
        """Write a raw operating mode; the caller holds the write lock."""
        if new_mode is not None and self.operation_mode != new_mode:
            await self._write_field("operating_mode", new_mode)

    @property
    def hvac_mode(self) -> HVACMode | None:
        """Return current operation ie. heat, cool, idle."""
        mode = self.operation_mode
        return self._hvac_by_mode.get(mode) if mode is not None else None

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set new operation mode."""
        await self._async_write_operating_mode(self._mode_by_hvac.get(hvac_mode))

    async def async_turn_on(self) -> None:
        """Start the mode behind AUTO unless the heat pump is running already.

        Home Assistant's default sets an HVAC mode whatever the entity shows.
        On a heat pump in eco or comfort operation that ended the mode, moved
        the target to another setpoint and spent a write, although the entity
        was on. Standby and emergency operation show as AUTO too but do not
        heat the rooms to a setpoint, so turn_on still leaves them, like OFF
        and an unknown mode.
        """
        async with self.coordinator.write_lock:
            if self.operation_mode in self._running_modes:
                return
            await self._write_operating_mode_locked(self._mode_by_hvac[HVACMode.AUTO])

    @property
    def preset_mode(self) -> str | None:
        """Return current preset mode."""
        mode = self.operation_mode
        return self._preset_by_mode.get(mode) if mode is not None else None

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Set new target preset mode."""
        await self._async_write_operating_mode(self._mode_by_preset.get(preset_mode))

    def _read_accessor(self, accessor: ValueAccessor) -> float | int | None:
        """Read a value via accessor callable."""
        return self.coordinator.get_value(accessor)

    def _read_written_or_device(
        self,
        field: str | None,
        accessor: ValueAccessor,
        component: str | None = None,
    ) -> float | int | None:
        """Return the value written to ``field`` until the device confirmed it."""
        pending = self.coordinator.pending_value(
            component or self.write_component, field
        )
        if pending is not None:
            return pending
        return self.coordinator.get_value(accessor)

    async def _write_field(
        self, field: str, value: float | int, component: str | None = None
    ) -> None:
        """Write a component field reference."""
        await self.coordinator.write_component_value(
            component or self.write_component,
            field,
            value,
        )


class StiebelEltronWPMClimateEntity(StiebelEltronISGClimateEntity):
    """stiebel_eltron_isg climate class for wpm."""

    _hvac_by_mode = WPM_TO_HA_HVAC
    _mode_by_hvac = HA_TO_WPM_HVAC
    _preset_by_mode = WPM_TO_HA_PRESET
    _mode_by_preset = HA_TO_WPM_PRESET
    # Program, comfort and eco operation.
    _running_modes = frozenset({2, 3, ECO_MODE})
    _attr_hvac_modes = [HVACMode.AUTO, HVACMode.OFF]
    _attr_preset_modes = [
        PRESET_READY,
        PRESET_PROGRAM,
        PRESET_ECO,
        PRESET_COMFORT,
        PRESET_WATER_HEATING,
        PRESET_EMERGENCY,
    ]


class StiebelEltronLWZClimateEntity(StiebelEltronISGClimateEntity):
    """stiebel_eltron_isg climate class for lwz."""

    _hvac_by_mode = LWZ_TO_HA_HVAC
    _mode_by_hvac = HA_TO_LWZ_HVAC
    _preset_by_mode = LWZ_TO_HA_PRESET
    _mode_by_preset = HA_TO_LWZ_PRESET
    # Automatic, comfort, eco and manual operation.
    _running_modes = frozenset({11, 3, ECO_MODE, MANUAL_MODE})
    _attr_hvac_modes = [HVACMode.AUTO, HVACMode.OFF, HVACMode.HEAT]
    _attr_preset_modes = [
        PRESET_READY,
        PRESET_AUTO,
        PRESET_MANUAL,
        PRESET_ECO,
        PRESET_COMFORT,
        PRESET_WATER_HEATING,
        PRESET_EMERGENCY,
    ]
    _attr_fan_modes = [FAN_OFF, FAN_LOW, FAN_MEDIUM, FAN_HIGH]
    _attr_supported_features = _BASE_FEATURES | ClimateEntityFeature.FAN_MODE

    @property
    def _fan_stage_field(self) -> str | None:
        """Return the fan stage field of the current operating mode.

        None while the mode is unknown: every mode runs its own stage, so there
        is no field to show, and none that a write could safely go to.
        """
        mode = self.operation_mode
        if mode is None:
            return None
        if mode == ECO_MODE:
            return "night_stage"
        if mode == MANUAL_MODE:
            return "manual_stage"
        return "day_stage"

    @property
    def fan_mode(self) -> str | None:
        """Return the fan setting. Requires ClimateEntityFeature.FAN_MODE."""
        field = self._fan_stage_field
        if field is None:
            return None
        value = self._read_written_or_device(
            field, lambda api: getattr(api.system_parameters, field)
        )
        if value is None:
            return None
        return LWZ_TO_HA_FAN.get(int(value))

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        """Set new target fan mode."""
        new_mode = HA_TO_LWZ_FAN.get(fan_mode)
        if new_mode is None:
            return
        async with self.coordinator.write_lock:
            field = self._fan_stage_field
            if field is None:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="operating_mode_unknown",
                )
            if self.fan_mode != fan_mode:
                await self._write_field(field, new_mode)
