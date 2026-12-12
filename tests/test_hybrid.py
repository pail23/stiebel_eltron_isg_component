"""Modbus first, the ISG web interface for the rest and as the fallback."""

import asyncio
from collections.abc import Generator
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from modbus_connection import ModbusError
from pystiebeleltron import StiebelEltronModbusError, UnknownControllerModelError
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.stiebel_eltron_isg.const import (
    CONF_USE_HTTP,
    CONF_USE_MODBUS,
    DOMAIN,
)
from custom_components.stiebel_eltron_isg.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.stiebel_eltron_isg.entity import async_add_when_valued
from custom_components.stiebel_eltron_isg.http.const import (
    HW_VERSION_KEY,
    SW_VERSION_KEY,
)
from custom_components.stiebel_eltron_isg.http.scraper import (
    StiebelEltronScrapingClientAuthenticationError,
    StiebelEltronScrapingClientCommunicationError,
)
from custom_components.stiebel_eltron_isg.value_sources import (
    LWZ_PAIRS,
    WPM_PAIRS,
    modbus_pair,
    web_shown_modbus_keys,
)
from custom_components.stiebel_eltron_isg.values import is_unavailable_marker

ENTRY_ID = "stiebel_eltron_hybrid"
# A web value Modbus also reads, and one only the web interface shows.
SHARED_KEY = "outside_temperature"
WEB_ONLY_KEY = "compressor_speed_actual"
WEB_DATA = {SHARED_KEY: 4.5, WEB_ONLY_KEY: 52.0, "source_pump_power": 60.0}


@pytest.fixture(autouse=True)
def mock_web_client() -> Generator[MagicMock]:
    """Answer every web interface read with ``WEB_DATA``."""
    with (
        patch(
            "custom_components.stiebel_eltron_isg.http.scraper."
            "StiebelEltronScrapingClient.async_fetch_all",
            new=AsyncMock(return_value=WEB_DATA),
        ) as fetch_all,
        patch(
            "custom_components.stiebel_eltron_isg.http.scraper."
            "StiebelEltronScrapingClient.versions",
            return_value={},
        ),
    ):
        yield fetch_all


@pytest.fixture(autouse=True)
def modbus_outside_temperature(mock_wpm_api: MagicMock) -> None:
    """Let Modbus read the outside temperature, so its entity is created."""
    mock_wpm_api.system_values.outside_temperature = 4.5


def _entry(*, use_modbus: bool, use_http: bool) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Stiebel Eltron",
        data={
            CONF_HOST: "1.1.1.1",
            CONF_PORT: 502,
            CONF_USE_MODBUS: use_modbus,
            CONF_USE_HTTP: use_http,
        },
        entry_id=ENTRY_ID,
    )


def _platform_of(hass: HomeAssistant, unique_id_suffix: str) -> str | None:
    """Return the platform of the entity with that unique id, None if none."""
    for entity in er.async_entries_for_config_entry(er.async_get(hass), ENTRY_ID):
        if entity.unique_id == f"{ENTRY_ID}_{unique_id_suffix}":
            return entity.domain
    return None


def test_pairs_only_name_web_keys_once() -> None:
    """Every web value is either Modbus or web, never both."""
    for pairs in (WPM_PAIRS, LWZ_PAIRS):
        modbus_keys = [key for pair in pairs.values() for key in pair.modbus_keys]
        assert len(modbus_keys) == len(set(modbus_keys)), "a Modbus key twice"
    assert modbus_pair(SHARED_KEY, "wpm") is not None
    assert modbus_pair(SHARED_KEY, None) is None
    assert modbus_pair(WEB_ONLY_KEY, "wpm") is None


async def test_web_interface_only(
    hass: HomeAssistant, mock_get_controller_model: MagicMock
) -> None:
    """An ISG without Modbus shows every web value and no controls."""
    entry = _entry(use_modbus=False, use_http=True)
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    mock_get_controller_model.assert_not_called()
    assert entry.runtime_data.modbus is None
    assert _platform_of(hass, f"http_{SHARED_KEY}") == "sensor"
    assert _platform_of(hass, f"http_{WEB_ONLY_KEY}") == "sensor"
    domains = {
        entity.domain
        for entity in er.async_entries_for_config_entry(er.async_get(hass), ENTRY_ID)
    }
    assert domains <= {"sensor", "binary_sensor"}


async def test_modbus_wins_for_shared_values(hass: HomeAssistant) -> None:
    """With Modbus, the web interface only adds what Modbus does not read."""
    entry = _entry(use_modbus=True, use_http=True)
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert _platform_of(hass, "outdoor_temperature") == "sensor"
    assert _platform_of(hass, f"http_{SHARED_KEY}") is None
    assert _platform_of(hass, f"http_{WEB_ONLY_KEY}") == "sensor"

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    sources = {
        value["key"]: value["source"] for value in diagnostics["value_sources"].values()
    }
    assert sources["outdoor_temperature"] == "modbus"
    assert sources[WEB_ONLY_KEY] == "http"
    assert diagnostics["value_pairs"][SHARED_KEY]["web_value"] == 4.5
    assert diagnostics["value_pairs"][SHARED_KEY]["modbus_key"] == "outdoor_temperature"


async def test_unreachable_modbus_falls_back_to_the_web_interface(
    hass: HomeAssistant, mock_get_controller_model: MagicMock
) -> None:
    """A Modbus outage at setup does not take the web values down with it."""
    mock_get_controller_model.side_effect = StiebelEltronModbusError
    entry = _entry(use_modbus=True, use_http=True)
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.modbus is None
    assert _platform_of(hass, f"http_{SHARED_KEY}") == "sensor"
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"modbus_unreachable_{ENTRY_ID}")


async def test_unreachable_modbus_without_web_interface_retries(
    hass: HomeAssistant, mock_get_controller_model: MagicMock
) -> None:
    """Without the web interface, a Modbus outage keeps the entry retrying."""
    mock_get_controller_model.side_effect = StiebelEltronModbusError
    entry = _entry(use_modbus=True, use_http=False)
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)

    assert entry.state is ConfigEntryState.SETUP_RETRY


@pytest.mark.parametrize(
    ("modbus_error", "use_modbus"),
    [
        # Modbus may only be unreachable for the moment: it stays on.
        (StiebelEltronModbusError, True),
        # No register layout for this controller: only the web can be read.
        (UnknownControllerModelError(165), False),
    ],
)
async def test_config_flow_uses_web_interface_without_modbus(
    hass: HomeAssistant,
    mock_get_controller_model: MagicMock,
    mock_check_web_interface: MagicMock,
    modbus_error: Exception,
    use_modbus: bool,
) -> None:
    """An ISG that only answers on the web interface is set up with it."""
    mock_get_controller_model.side_effect = modbus_error
    mock_check_web_interface.return_value = None

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HOST: "1.1.1.1", CONF_PORT: 502, CONF_USERNAME: "u", CONF_PASSWORD: "p"},
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        CONF_HOST: "1.1.1.1",
        CONF_PORT: 502,
        CONF_USE_MODBUS: use_modbus,
        CONF_USE_HTTP: True,
        CONF_USERNAME: "u",
        CONF_PASSWORD: "p",
    }


async def test_config_flow_refuses_a_modbus_link_conflict(
    hass: HomeAssistant,
    mock_get_controller_model: MagicMock,
    mock_check_web_interface: MagicMock,
) -> None:
    """A Modbus setting conflict is shown, not hidden behind the web interface."""
    mock_get_controller_model.side_effect = HomeAssistantError
    mock_check_web_interface.return_value = None

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "1.1.1.1", CONF_PORT: 502}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "link_conflict"}


async def test_config_flow_reports_wrong_web_login(
    hass: HomeAssistant, mock_check_web_interface: MagicMock
) -> None:
    """A login given for the web interface that it rejects is an error."""
    mock_check_web_interface.return_value = "invalid_auth"

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HOST: "1.1.1.1", CONF_PORT: 502, CONF_USERNAME: "u", CONF_PASSWORD: "x"},
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}


async def test_web_value_stands_in_where_modbus_has_none(
    hass: HomeAssistant, mock_wpm_api: MagicMock
) -> None:
    """A paired value this controller does not serve over Modbus comes from the web."""
    entry = _entry(use_modbus=True, use_http=True)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert _platform_of(hass, f"http_{SHARED_KEY}") is None

    # The Modbus entity exists but its register holds no value on this
    # controller.
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{ENTRY_ID}_outdoor_temperature"
    )
    modbus = entry.runtime_data.modbus
    with patch.object(modbus, "key_has_value", return_value=False):
        hass.states.async_set(entity_id, "unavailable")
        await entry.runtime_data.http.coordinator.async_refresh()
        await hass.async_block_till_done()

    assert _platform_of(hass, f"http_{SHARED_KEY}") == "sensor"

    # Once Modbus serves the value, the stand-in goes again.
    hass.states.async_set(entity_id, "4.5")
    await entry.runtime_data.http.coordinator.async_refresh()
    await hass.async_block_till_done()

    assert _platform_of(hass, f"http_{SHARED_KEY}") is None


async def test_no_web_duplicate_before_the_modbus_state(
    hass: HomeAssistant, mock_wpm_api: MagicMock
) -> None:
    """A filled register keeps the web value out, even before Modbus has a state.

    On a new entry the Modbus entities are added with the first web update, so
    the web side may look before their first state is written.
    """
    entry = _entry(use_modbus=True, use_http=True)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{ENTRY_ID}_outdoor_temperature"
    )
    hass.states.async_remove(entity_id)
    await entry.runtime_data.http.coordinator.async_refresh()
    await hass.async_block_till_done()

    assert _platform_of(hass, f"http_{SHARED_KEY}") is None


async def test_day_counters_show_the_web_value(hass: HomeAssistant) -> None:
    """A Modbus day counter keeps its entity but shows the precise web value."""
    entry = _entry(use_modbus=True, use_http=True)
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    # Day counters are disabled by default; this installation turned it on.
    registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{ENTRY_ID}_produced_heating_today",
        config_entry=entry,
        suggested_object_id="produced_heating_today",
    )
    with patch(
        "custom_components.stiebel_eltron_isg.http.scraper."
        "StiebelEltronScrapingClient.async_fetch_all",
        new=AsyncMock(return_value={**WEB_DATA, "heating_energy": 11.174}),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert hass.states.get("sensor.produced_heating_today").state == "11.174"
    assert _platform_of(hass, "http_heating_energy") is None
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert (
        diagnostics["value_sources"]["sensor.produced_heating_today"]["source"]
        == "http"
    )


async def test_duplicate_web_entity_is_removed_once_modbus_serves(
    hass: HomeAssistant,
) -> None:
    """A web stand-in left from an earlier run goes when Modbus reads the value."""
    entry = _entry(use_modbus=True, use_http=True)
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "sensor", DOMAIN, f"{ENTRY_ID}_http_{SHARED_KEY}", config_entry=entry
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    # Modbus reads the outside temperature on this controller.
    entity_id = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{ENTRY_ID}_outdoor_temperature"
    )
    hass.states.async_set(entity_id, "4.5")
    await entry.runtime_data.http.coordinator.async_refresh()
    await hass.async_block_till_done()

    assert _platform_of(hass, f"http_{SHARED_KEY}") is None


def test_unavailable_markers_are_no_values() -> None:
    """Marker values the library passes through are treated as missing."""
    assert is_unavailable_marker(-3276.4)
    assert is_unavailable_marker(-32768)
    assert is_unavailable_marker(-2867.2)
    assert is_unavailable_marker(327.67)
    assert not is_unavailable_marker(21.5)
    # An energy counter may reach this number of kWh.
    assert not is_unavailable_marker(32767)


async def test_new_entries_get_modbus_entities_once_they_have_a_value(
    hass: HomeAssistant, mock_wpm_api: MagicMock
) -> None:
    """A register this controller leaves empty gets no entity until it has a value."""
    mock_wpm_api.system_values.actual_buffer_temperature = None
    entry = _entry(use_modbus=True, use_http=False)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert _platform_of(hass, "outdoor_temperature") == "sensor"
    assert _platform_of(hass, "actual_temperature_buffer") is None

    mock_wpm_api.system_values.actual_buffer_temperature = 38.5
    await entry.runtime_data.modbus.async_refresh()
    await hass.async_block_till_done()

    assert _platform_of(hass, "actual_temperature_buffer") == "sensor"


async def test_scan_registers_action(hass: HomeAssistant) -> None:
    """The scan action answers with the scan and keeps it for the diagnostics."""
    entry = _entry(use_modbus=True, use_http=True)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    scan = {"summary": {"registers_read": 1}}
    with patch(
        "custom_components.stiebel_eltron_isg.services.async_scan_registers",
        new=AsyncMock(return_value=scan),
    ) as scan_registers:
        response = await hass.services.async_call(
            DOMAIN,
            "scan_registers",
            {"config_entry_id": entry.entry_id, "mode": "full"},
            blocking=True,
            return_response=True,
        )

    assert response == scan
    assert scan_registers.await_args.args[1] == WEB_DATA
    assert scan_registers.await_args.args[2] == "full"
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["register_scan"] == scan


async def test_scan_registers_needs_modbus(hass: HomeAssistant) -> None:
    """An entry that reads no Modbus has nothing to scan."""
    entry = _entry(use_modbus=False, use_http=True)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "scan_registers",
            {"config_entry_id": entry.entry_id},
            blocking=True,
            return_response=True,
        )


@pytest.mark.parametrize(("modbus_value", "web_created"), [(None, True), (4.5, False)])
async def test_disabled_modbus_entity_counts_by_its_register(
    hass: HomeAssistant,
    mock_wpm_api: MagicMock,
    modbus_value: float | None,
    web_created: bool,
) -> None:
    """A disabled Modbus entity only keeps the web stand-in out if it has a value.

    Disabling an empty Modbus entity must not take the web value with it.
    """
    entry = _entry(use_modbus=True, use_http=True)
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{ENTRY_ID}_outdoor_temperature",
        config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    mock_wpm_api.system_values.outside_temperature = modbus_value
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await entry.runtime_data.http.coordinator.async_refresh()
    await hass.async_block_till_done()

    assert (_platform_of(hass, f"http_{SHARED_KEY}") == "sensor") is web_created


async def test_sg_ready_switch_falls_back_to_the_web_state(
    hass: HomeAssistant, mock_wpm_api: MagicMock
) -> None:
    """An SG Ready input that Modbus cannot read back shows the web state."""
    mock_wpm_api.energy_management_settings.sg_ready_input_2 = None
    entry = _entry(use_modbus=True, use_http=True)
    entry.add_to_hass(hass)
    with patch(
        "custom_components.stiebel_eltron_isg.http.scraper."
        "StiebelEltronScrapingClient.async_fetch_all",
        new=AsyncMock(return_value={**WEB_DATA, "sg_ready_input_2": True}),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        await entry.runtime_data.http.coordinator.async_refresh()
        await hass.async_block_till_done()

    entity_id = er.async_get(hass).async_get_entity_id(
        "switch", DOMAIN, f"{ENTRY_ID}_sg_ready_input_2"
    )
    assert hass.states.get(entity_id).state == "on"


async def test_disabled_entities_without_value_are_removed(
    hass: HomeAssistant, mock_wpm_api: MagicMock
) -> None:
    """Disabled entities that hold nothing on this controller leave the registry.

    An entity the controller family does not offer (the filter of an LWZ on a
    WPM) and a disabled one whose register is empty go; a disabled one with a
    value and an enabled empty one stay.
    """
    entry = _entry(use_modbus=True, use_http=False)
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    disabled = er.RegistryEntryDisabler.USER

    def _add(domain: str, key: str, disabled_by: er.RegistryEntryDisabler | None):
        registry.async_get_or_create(
            domain,
            DOMAIN,
            f"{ENTRY_ID}_{key}",
            config_entry=entry,
            disabled_by=disabled_by,
        )

    _add("binary_sensor", "filter", disabled)  # LWZ only
    _add("sensor", "outdoor_temperature", disabled)  # has a value
    _add("sensor", "actual_temperature_fek", disabled)  # empty register
    _add("sensor", "actual_temperature_hk2", None)  # empty, but enabled
    mock_wpm_api.system_values.actual_temperature_fek = None
    mock_wpm_api.system_values.actual_temperature_hk_2 = None
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert _platform_of(hass, "filter") is None
    assert _platform_of(hass, "actual_temperature_fek") is None
    assert _platform_of(hass, "outdoor_temperature") == "sensor"
    assert _platform_of(hass, "actual_temperature_hk2") == "sensor"


@pytest.mark.parametrize(("cascade", "enabled"), [(False, False), (True, True)])
async def test_heat_pump_1_values_repeat_the_system_value_without_cascade(
    hass: HomeAssistant, mock_wpm_api: MagicMock, cascade: bool, enabled: bool
) -> None:
    """With a single heat pump, its return temperature repeats the system one."""
    heat_pumps = [MagicMock(), MagicMock()]
    for heat_pump in heat_pumps:
        for field in (
            "flow_temperature",
            "return_temperature",
            "hot_gas_temperature",
            "low_pressure",
            "high_pressure",
            "wp_water_flow_rate",
        ):
            setattr(heat_pump, field, None)
    heat_pumps[0].return_temperature = 30.5
    if cascade:
        heat_pumps[1].return_temperature = 31.0
    mock_wpm_api.system_values.heat_pumps = heat_pumps
    mock_wpm_api.system_values.actual_return_temperature = 30.5
    entry = _entry(use_modbus=True, use_http=False)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{ENTRY_ID}_return_temperature_wp1"
    )
    assert entity_id is not None
    assert (registry.async_get(entity_id).disabled_by is None) is enabled


async def test_web_interface_decides_which_modbus_sensors_start_enabled(
    hass: HomeAssistant, mock_wpm_api: MagicMock
) -> None:
    """A new Modbus sensor the web interface does not show starts disabled.

    The outdoor temperature is on the web pages and stays enabled; the FEK
    temperature is not and can be enabled when needed; the error state is
    always shown.
    """
    mock_wpm_api.system_values.outside_temperature = 4.5
    mock_wpm_api.system_values.actual_temperature_fek = 21.0
    entry = _entry(use_modbus=True, use_http=True)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)

    def _enabled(domain: str, key: str) -> bool:
        entity_id = registry.async_get_entity_id(domain, DOMAIN, f"{ENTRY_ID}_{key}")
        assert entity_id is not None, key
        return registry.async_get(entity_id).disabled_by is None

    assert _enabled("sensor", "outdoor_temperature")
    assert not _enabled("sensor", "actual_temperature_fek")
    assert _enabled("sensor", "active_error")


async def test_without_web_interface_every_modbus_sensor_starts_enabled(
    hass: HomeAssistant, mock_wpm_api: MagicMock
) -> None:
    """Without the web interface nothing tells which values the plant shows."""
    mock_wpm_api.system_values.actual_temperature_fek = 21.0
    entry = _entry(use_modbus=True, use_http=False)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{ENTRY_ID}_actual_temperature_fek"
    )
    assert registry.async_get(entity_id).disabled_by is None


def test_values_the_web_shows_in_another_form_count_as_shown() -> None:
    """Energy counters and single heat pump system values follow their source."""
    from custom_components.stiebel_eltron_isg.entity import _with_derived  # noqa: PLC0415

    shown = _with_derived(
        frozenset({"produced_heating_total", "return_temperature_wp1"})
    )
    assert {"produced_heating", "return_temperature"} <= shown
    assert "consumed_heating" not in shown


@pytest.mark.parametrize(("pressure", "enabled"), [(23.1, True), (0.0, False)])
def test_refrigerant_values_are_enabled_when_plausible(
    pressure: float, enabled: bool
) -> None:
    """High pressure starts enabled only with a measurement in a sane range."""
    from custom_components.stiebel_eltron_isg.entity import _is_plausible  # noqa: PLC0415

    coordinator = MagicMock()
    coordinator.get_value.return_value = pressure
    description = MagicMock(key="high_pressure")
    assert _is_plausible(coordinator, description) is enabled
    assert not _is_plausible(coordinator, MagicMock(key="outdoor_temperature"))


@pytest.mark.parametrize(
    ("parameters", "can_cool", "has_dhw"),
    [
        (
            {"set_flow_temperature_area": 15.0, "comfort_temperature_dhw": 46.0},
            True,
            True,
        ),
        (
            {"set_flow_temperature_area": None, "comfort_temperature_dhw": None},
            False,
            False,
        ),
    ],
)
async def test_functions_are_read_from_the_setpoints(
    hass: HomeAssistant,
    mock_wpm_api: MagicMock,
    parameters: dict[str, float | None],
    can_cool: bool,
    has_dhw: bool,
) -> None:
    """Cooling and hot water entities start disabled on plants without them."""
    for field in (
        "set_room_temperature_area",
        "set_room_temperature_fan",
        "set_flow_temperature_fan",
        "set_temperature_cc_1_hk_1",
        "eco_temperature_dhw",
    ):
        setattr(mock_wpm_api.system_parameters, field, None)
    for field, value in parameters.items():
        setattr(mock_wpm_api.system_parameters, field, value)
    mock_wpm_api.system_state.operating_status = 0
    entry = _entry(use_modbus=True, use_http=False)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    coordinator = entry.runtime_data.modbus
    assert coordinator.can_cool is can_cool
    assert coordinator.has_dhw is has_dhw
    registry = er.async_get(hass)
    for domain, key, enabled in (
        ("binary_sensor", "is_cooling", can_cool),
        ("binary_sensor", "is_summer_mode", True),
    ):
        entity_id = registry.async_get_entity_id(domain, DOMAIN, f"{ENTRY_ID}_{key}")
        assert entity_id is not None, key
        assert (registry.async_get(entity_id).disabled_by is None) is enabled, key


async def test_empty_setpoints_get_no_heating_circuit_or_number(
    hass: HomeAssistant, mock_wpm_api: MagicMock
) -> None:
    """A heating circuit the plant lacks keeps its setpoints empty: no entity."""
    mock_wpm_api.system_parameters.comfort_temperature_hk_1 = 20.0
    mock_wpm_api.system_parameters.eco_temperature_hk_1 = 18.0
    mock_wpm_api.system_parameters.comfort_temperature_hk_2 = None
    mock_wpm_api.system_parameters.eco_temperature_hk_2 = None
    entry = _entry(use_modbus=True, use_http=False)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)

    def _exists(domain: str, key: str) -> bool:
        return (
            registry.async_get_entity_id(domain, DOMAIN, f"{ENTRY_ID}_{key}")
            is not None
        )

    assert _exists("climate", "climate_hk_1")
    assert _exists("number", "comfort_temperature_target_hk1")
    assert not _exists("climate", "climate_hk_2")
    assert not _exists("number", "comfort_temperature_target_hk2")


async def test_first_setup_reads_the_slow_pages_at_once(hass: HomeAssistant) -> None:
    """The energy pages decide what starts enabled, so a new entry reads them."""
    deferrals: list[float] = []
    with patch(
        "custom_components.stiebel_eltron_isg.http.scraper."
        "StiebelEltronScrapingClient.defer_slow_pages",
        side_effect=deferrals.append,
        autospec=False,
    ):
        entry = _entry(use_modbus=True, use_http=True)
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert deferrals[-1] == 0


async def test_day_counter_starts_enabled_when_the_web_shows_it(
    hass: HomeAssistant, mock_wpm_api: MagicMock, mock_web_client: AsyncMock
) -> None:
    """A day counter shows the web value, so it is no longer opt-in there."""
    mock_web_client.return_value = WEB_DATA | {"heating_energy": 12.5}
    mock_wpm_api.energy_data.vd_heating_day = 12
    mock_wpm_api.energy_data.vd_heating_day_consumed = 3
    entry = _entry(use_modbus=True, use_http=True)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    shown = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{ENTRY_ID}_produced_heating_today"
    )
    hidden = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{ENTRY_ID}_consumed_heating_today"
    )
    assert shown is not None
    assert hidden is not None
    assert registry.async_get(shown).disabled_by is None
    assert registry.async_get(hidden).disabled_by is not None


async def test_setup_does_not_wait_for_the_web_interface(
    hass: HomeAssistant, mock_wpm_api: MagicMock, mock_web_client: AsyncMock
) -> None:
    """A new entry sets up at once; its Modbus sensors follow the web answer."""
    answer = asyncio.Event()

    async def _slow_fetch(*_args: object, **_kwargs: object) -> dict[str, object]:
        await answer.wait()
        return WEB_DATA

    mock_web_client.side_effect = _slow_fetch
    mock_wpm_api.system_values.outside_temperature = 4.5
    entry = _entry(use_modbus=True, use_http=True)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=False)

    registry = er.async_get(hass)
    unique_id = f"{ENTRY_ID}_outdoor_temperature"
    assert entry.state is ConfigEntryState.LOADED
    assert registry.async_get_entity_id("sensor", DOMAIN, unique_id) is None

    answer.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert registry.async_get_entity_id("sensor", DOMAIN, unique_id) is not None


async def test_wrong_web_login_without_modbus_is_reported(
    hass: HomeAssistant,
    mock_get_controller_model: MagicMock,
    mock_check_web_interface: MagicMock,
) -> None:
    """Without Modbus, a rejected web login is the error, not the Modbus one."""
    mock_get_controller_model.side_effect = StiebelEltronModbusError
    mock_check_web_interface.return_value = "invalid_auth"

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "1.1.1.1", CONF_PORT: 502}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}


async def test_reauth_keeps_the_entry_and_replaces_the_login(
    hass: HomeAssistant, mock_check_web_interface: MagicMock
) -> None:
    """A new login is checked before it replaces the old one."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="ISG",
        data={
            **_entry(use_modbus=False, use_http=True).data,
            CONF_USERNAME: "old",
            CONF_PASSWORD: "old",
        },
        entry_id=ENTRY_ID,
    )
    entry.add_to_hass(hass)

    result = await entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"

    mock_check_web_interface.return_value = "invalid_auth"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: "new", CONF_PASSWORD: "wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}

    mock_check_web_interface.return_value = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: "new", CONF_PASSWORD: "right"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_USERNAME] == "new"
    assert entry.data[CONF_PASSWORD] == "right"
    assert entry.data[CONF_HOST] == "1.1.1.1"


async def test_reauth_without_a_login_removes_it(
    hass: HomeAssistant, mock_check_web_interface: MagicMock
) -> None:
    """An ISG whose login was switched off is read without one."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="ISG",
        data={
            CONF_HOST: "1.1.1.1",
            CONF_USE_MODBUS: False,
            CONF_USE_HTTP: True,
            CONF_USERNAME: "old",
            CONF_PASSWORD: "old",
        },
        entry_id=ENTRY_ID,
    )
    entry.add_to_hass(hass)
    mock_check_web_interface.return_value = None

    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()

    assert result["reason"] == "reauth_successful"
    assert CONF_USERNAME not in entry.data
    assert CONF_PASSWORD not in entry.data


@pytest.mark.parametrize(
    ("error", "reauth"),
    [
        (StiebelEltronScrapingClientAuthenticationError("login"), True),
        (StiebelEltronScrapingClientCommunicationError("timeout"), False),
    ],
)
async def test_failed_web_update(
    hass: HomeAssistant, mock_web_client: AsyncMock, error: Exception, reauth: bool
) -> None:
    """A rejected login asks for a new one; other errors only fail the update."""
    entry = _entry(use_modbus=False, use_http=True)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data.http.coordinator

    mock_web_client.side_effect = error
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert not coordinator.last_update_success
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert any(flow["context"]["source"] == "reauth" for flow in flows) is reauth


async def test_new_software_versions_reach_the_device(hass: HomeAssistant) -> None:
    """A changed ISG or controller software is shown on the device."""
    entry = _entry(use_modbus=False, use_http=True)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data.http.coordinator

    with patch(
        "custom_components.stiebel_eltron_isg.http.scraper."
        "StiebelEltronScrapingClient.versions",
        return_value={SW_VERSION_KEY: "12.2.3", HW_VERSION_KEY: "449.11"},
    ):
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, ENTRY_ID), ENTRY_ID
    )
    assert device is not None
    assert device.sw_version == "12.2.3"
    assert device.hw_version == "449.11"


async def test_scan_registers_reports_a_modbus_error(hass: HomeAssistant) -> None:
    """A scan that fails on Modbus is an error of the action."""
    entry = _entry(use_modbus=True, use_http=True)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    with (
        patch(
            "custom_components.stiebel_eltron_isg.services.async_scan_registers",
            new=AsyncMock(side_effect=ModbusError("gone")),
        ),
        pytest.raises(HomeAssistantError),
    ):
        await hass.services.async_call(
            DOMAIN,
            "scan_registers",
            {"config_entry_id": entry.entry_id},
            blocking=True,
            return_response=True,
        )


async def test_scan_registers_needs_a_loaded_entry(hass: HomeAssistant) -> None:
    """Unknown and unloaded entries cannot be scanned."""
    entry = _entry(use_modbus=True, use_http=True)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    other = MockConfigEntry(domain=DOMAIN, data={CONF_HOST: "2.2.2.2"})
    other.add_to_hass(hass)

    for entry_id in ("unknown", other.entry_id):
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                "scan_registers",
                {"config_entry_id": entry_id},
                blocking=True,
                return_response=True,
            )


def test_web_values_judge_nothing_without_data_or_pairs() -> None:
    """Without web data or a known controller family nothing is judged."""
    assert web_shown_modbus_keys(None, "wpm") is None
    assert web_shown_modbus_keys(WEB_DATA, None) is None
    assert web_shown_modbus_keys(WEB_DATA, "unknown") is None
    assert web_shown_modbus_keys(WEB_DATA, "wpm")


def test_valued_entities_need_modbus() -> None:
    """An entry without Modbus adds no Modbus entities."""
    entry = MagicMock()
    entry.runtime_data.modbus = None
    add_entities = MagicMock()

    async_add_when_valued(MagicMock(), entry, [MagicMock()], MagicMock(), add_entities)

    add_entities.assert_not_called()


async def test_reconfigure_never_shows_the_password(
    hass: HomeAssistant, mock_check_web_interface: MagicMock
) -> None:
    """The stored password is kept, but never sent back to the form."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="ISG",
        data={
            **_entry(use_modbus=True, use_http=True).data,
            CONF_USERNAME: "user",
            CONF_PASSWORD: "secret",
        },
        entry_id=ENTRY_ID,
    )
    entry.add_to_hass(hass)
    mock_check_web_interface.return_value = None

    result = await entry.start_reconfigure_flow(hass)
    suggested = {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
        if key.description and "suggested_value" in key.description
    }
    assert suggested[CONF_USERNAME] == "user"
    assert CONF_PASSWORD not in suggested

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HOST: "1.1.1.1", CONF_PORT: 502, CONF_USERNAME: "user"},
    )
    await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    assert mock_check_web_interface.call_args.args[2:] == ("user", "secret")
    assert entry.data[CONF_PASSWORD] == "secret"
