"""Test the STIEBEL ELTRON config flow."""

from unittest.mock import MagicMock, patch

from homeassistant.components.modbus import async_get_temporary_unit
from homeassistant.config_entries import SOURCE_DHCP, SOURCE_RECONFIGURE, SOURCE_USER
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from modbus_connection import ModbusTcpParams, ModbusTlsParams
from modbus_connection.mock import MockModbusConnection
from pystiebeleltron import (
    ControllerModel,
    StiebelEltronModbusError,
    UnknownControllerModelError,
)
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.stiebel_eltron_isg.const import DOMAIN, UNIT_ID
from custom_components.stiebel_eltron_isg.coordinator import CONTROLLER_FAMILIES

USER_INPUT = {CONF_HOST: "1.1.1.1", CONF_PORT: 502}
RECONFIGURE_INPUT = {CONF_HOST: "2.2.2.2", CONF_PORT: 502}
DHCP_DISCOVERY = DhcpServiceInfo(
    ip="1.1.1.2",
    hostname="servicewelt",
    macaddress="000000000001",
)


def assert_suggested_values(result, expected: dict[str, object]) -> None:
    """Assert the values Home Assistant will suggest in a config-flow form."""
    suggested_values = {
        key.schema: key.description["suggested_value"]
        for key in result["data_schema"].schema
        if key.description is not None and "suggested_value" in key.description
    }
    assert suggested_values == expected


async def test_full_flow(hass: HomeAssistant) -> None:
    """Test the full flow."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        USER_INPUT,
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Stiebel Eltron"
    assert result["data"] == USER_INPUT


async def test_user_flow_strips_the_host(
    hass: HomeAssistant, mock_modbus_connection_class: MagicMock
) -> None:
    """The controller check and the entry get the host without whitespace."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: " 1.1.1.1 ", CONF_PORT: 502}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == USER_INPUT
    # The controller check and the setup of the new entry both connect.
    assert {call.args for call in mock_modbus_connection_class.call_args_list} == {
        (ModbusTcpParams(host="1.1.1.1", port=502),)
    }


async def test_user_flow_with_padded_host_is_a_duplicate(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """The duplicate check compares the stripped host."""
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {**mock_config_entry.data, CONF_HOST: f"{mock_config_entry.data[CONF_HOST]} "},
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reconfigure_flow_strips_the_host(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_modbus_connection_class: MagicMock,
) -> None:
    """The controller check and the entry get the host without whitespace."""
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_RECONFIGURE, "entry_id": mock_config_entry.entry_id},
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "\t2.2.2.2 ", CONF_PORT: 502}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert mock_config_entry.data[CONF_HOST] == "2.2.2.2"
    # The controller check and the reload of the entry both connect.
    assert {call.args for call in mock_modbus_connection_class.call_args_list} == {
        (ModbusTcpParams(host="2.2.2.2", port=502),)
    }

    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("failing_fixture", "side_effect"),
    [
        pytest.param(
            "mock_get_controller_model", StiebelEltronModbusError, id="model_read"
        ),
    ],
)
async def test_form_cannot_connect(
    hass: HomeAssistant,
    request: pytest.FixtureRequest,
    failing_fixture: str,
    side_effect: type[Exception],
) -> None:
    """Test we handle a cannot connect error while opening or reading the device."""
    failing_mock = request.getfixturevalue(failing_fixture)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    failing_mock.side_effect = side_effect

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        USER_INPUT,
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}
    assert_suggested_values(result, USER_INPUT)

    failing_mock.side_effect = None

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        USER_INPUT,
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_form_cannot_acquire_shared_connection(
    hass: HomeAssistant,
) -> None:
    """Test a conflict in Home Assistant's shared connection is reported."""
    async with async_get_temporary_unit(
        hass,
        ModbusTlsParams(
            host=USER_INPUT[CONF_HOST],
            port=USER_INPUT[CONF_PORT],
        ),
        UNIT_ID,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            USER_INPUT,
        )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "link_conflict"}
    assert_suggested_values(result, USER_INPUT)


async def test_form_unknown_exception(
    hass: HomeAssistant,
    mock_get_controller_model: MagicMock,
) -> None:
    """Test we handle unknown exception."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    mock_get_controller_model.side_effect = Exception

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        USER_INPUT,
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "unknown"}
    assert_suggested_values(result, USER_INPUT)

    mock_get_controller_model.side_effect = None
    mock_get_controller_model.return_value = ControllerModel.LWZ  # Valid model (LWZ)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        USER_INPUT,
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_form_reports_unsupported_controller(
    hass: HomeAssistant,
    mock_get_controller_model: MagicMock,
    mock_modbus_connection: MockModbusConnection,
    mock_modbus_connection_class: MagicMock,
) -> None:
    """Test the user form reports an unsupported controller and its model ID."""
    mock_get_controller_model.side_effect = UnknownControllerModelError(165)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "unsupported_controller"}
    assert result["description_placeholders"] == {"model_id": "165"}
    assert_suggested_values(result, USER_INPUT)
    assert hass.config_entries.async_entries(DOMAIN) == []
    assert mock_modbus_connection.connected is False
    mock_modbus_connection_class.assert_called_once_with(
        ModbusTcpParams(host=USER_INPUT[CONF_HOST], port=USER_INPUT[CONF_PORT])
    )

    mock_get_controller_model.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_form_reports_model_without_register_layout(
    hass: HomeAssistant,
    mock_get_controller_model: MagicMock,
) -> None:
    """A model the library knows but this integration does not is refused.

    Setup would fail for it with a repair, so the flow must not create an
    entry for it.
    """
    mock_get_controller_model.return_value = ControllerModel.LWZ
    families = {
        model: family
        for model, family in CONTROLLER_FAMILIES.items()
        if model is not ControllerModel.LWZ
    }

    with patch.dict(CONTROLLER_FAMILIES, families, clear=True):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], USER_INPUT
        )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "unsupported_controller"}
    assert result["description_placeholders"] == {
        "model_id": str(ControllerModel.LWZ.value)
    }
    assert hass.config_entries.async_entries(DOMAIN) == []

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_reconfigure_flow(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test reconfiguration flow."""
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_RECONFIGURE, "entry_id": mock_config_entry.entry_id},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    assert_suggested_values(result, mock_config_entry.data)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        RECONFIGURE_INPUT,
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert mock_config_entry.data[CONF_HOST] == "2.2.2.2"

    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("side_effect", "expected_error"),
    [
        pytest.param(StiebelEltronModbusError, "cannot_connect", id="cannot_connect"),
        pytest.param(Exception, "unknown", id="unknown"),
    ],
)
async def test_reconfigure_flow_errors(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_get_controller_model: MagicMock,
    side_effect: type[Exception],
    expected_error: str,
) -> None:
    """Test error handling in reconfiguration flow."""
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_RECONFIGURE, "entry_id": mock_config_entry.entry_id},
    )
    assert result["type"] is FlowResultType.FORM

    mock_get_controller_model.side_effect = side_effect
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        RECONFIGURE_INPUT,
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": expected_error}
    assert_suggested_values(result, RECONFIGURE_INPUT)

    mock_get_controller_model.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        RECONFIGURE_INPUT,
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"

    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize("model_id", [0, 0x8000])
async def test_form_reports_a_controller_that_is_not_ready(
    hass: HomeAssistant,
    mock_get_controller_model: MagicMock,
    model_id: int,
) -> None:
    """An ISG that does not know its heat pump yet is not an unsupported model."""
    mock_get_controller_model.side_effect = UnknownControllerModelError(model_id)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data=USER_INPUT
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "controller_not_ready"}
    assert result["description_placeholders"] == {"model_id": str(model_id)}
    assert_suggested_values(result, USER_INPUT)

    mock_get_controller_model.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_reconfigure_reports_a_controller_that_is_not_ready(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_get_controller_model: MagicMock,
) -> None:
    """Reconfiguring to an ISG that is not ready keeps the stored address."""
    original_data = dict(mock_config_entry.data)
    mock_config_entry.add_to_hass(hass)
    mock_get_controller_model.side_effect = UnknownControllerModelError(0x8000)

    result = await mock_config_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], RECONFIGURE_INPUT
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "controller_not_ready"}
    assert result["description_placeholders"] == {"model_id": "32768"}
    assert dict(mock_config_entry.data) == original_data


async def test_dhcp_aborts_for_a_controller_that_is_not_ready(
    hass: HomeAssistant,
    mock_get_controller_model: MagicMock,
) -> None:
    """DHCP discovery does not offer an ISG that is not ready."""
    mock_get_controller_model.side_effect = UnknownControllerModelError(0x8000)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=DHCP_DISCOVERY
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "controller_not_ready"
    assert result["description_placeholders"] == {"model_id": "32768"}


async def test_reconfigure_reports_unsupported_controller(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_get_controller_model: MagicMock,
) -> None:
    """Test reconfiguration preserves data for an unsupported controller."""
    original_data = dict(mock_config_entry.data)
    mock_config_entry.add_to_hass(hass)
    mock_get_controller_model.side_effect = UnknownControllerModelError(165)

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_RECONFIGURE, "entry_id": mock_config_entry.entry_id},
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], RECONFIGURE_INPUT
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "unsupported_controller"}
    assert result["description_placeholders"] == {"model_id": "165"}
    assert_suggested_values(result, RECONFIGURE_INPUT)
    assert dict(mock_config_entry.data) == original_data

    mock_get_controller_model.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], RECONFIGURE_INPUT
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert dict(mock_config_entry.data) == RECONFIGURE_INPUT

    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()


async def test_reconfigure_flow_already_configured(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test reconfigure aborts if another entry already uses the given host/port."""
    other_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Stiebel Eltron",
        data=RECONFIGURE_INPUT,
        entry_id="stiebel_eltron_002",
    )

    mock_config_entry.add_to_hass(hass)
    other_entry.add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_RECONFIGURE, "entry_id": mock_config_entry.entry_id},
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        RECONFIGURE_INPUT,
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_already_configured(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test we handle already configured."""
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        USER_INPUT,
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_dhcp_discovery_flow(hass: HomeAssistant) -> None:
    """Test the full DHCP discovery flow."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=DHCP_DISCOVERY
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "discovery_confirm"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Stiebel Eltron"
    assert result["data"] == {CONF_HOST: "1.1.1.2", CONF_PORT: 502}
    assert result["result"].unique_id == "00:00:00:00:00:01"


async def test_dhcp_aborts_for_unsupported_controller(
    hass: HomeAssistant,
    mock_get_controller_model: MagicMock,
) -> None:
    """Test DHCP discovery reports an unsupported controller and its model ID."""
    mock_get_controller_model.side_effect = UnknownControllerModelError(165)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=DHCP_DISCOVERY
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unsupported_controller"
    assert result["description_placeholders"] == {"model_id": "165"}
    assert hass.config_entries.async_entries(DOMAIN) == []


async def test_dhcp_aborts_for_shared_connection_conflict(
    hass: HomeAssistant,
) -> None:
    """Test DHCP discovery reports incompatible shared link settings."""
    async with async_get_temporary_unit(
        hass,
        ModbusTlsParams(host=DHCP_DISCOVERY.ip, port=502),
        UNIT_ID,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_DHCP}, data=DHCP_DISCOVERY
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "link_conflict"
    assert hass.config_entries.async_entries(DOMAIN) == []


async def test_dhcp_discovery_updates_host(hass: HomeAssistant) -> None:
    """Test DHCP discovery updates the host of an entry with a matching MAC."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Stiebel Eltron",
        data={CONF_HOST: "1.1.1.1", CONF_PORT: 502},
        unique_id="00:00:00:00:00:01",
    )
    config_entry.add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=DHCP_DISCOVERY
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert config_entry.data[CONF_HOST] == "1.1.1.2"


async def test_dhcp_discovery_already_configured(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test DHCP discovery aborts for an already configured host."""
    mock_config_entry.add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_DHCP},
        data=DhcpServiceInfo(
            ip="1.1.1.1",
            hostname="servicewelt",
            macaddress="000000000001",
        ),
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize(
    ("side_effect", "expected_reason"),
    [
        pytest.param(StiebelEltronModbusError, "cannot_connect", id="cannot_connect"),
        pytest.param(Exception, "unknown", id="unknown"),
    ],
)
async def test_dhcp_discovery_errors(
    hass: HomeAssistant,
    mock_get_controller_model: MagicMock,
    side_effect: type[Exception],
    expected_reason: str,
) -> None:
    """Test DHCP discovery aborts when the device cannot be validated."""
    mock_get_controller_model.side_effect = side_effect

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=DHCP_DISCOVERY
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == expected_reason


async def test_dhcp_adopts_mac_for_manual_entry(hass: HomeAssistant) -> None:
    """Test DHCP discovery sets the MAC as unique ID of a manual entry."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Stiebel Eltron",
        data={CONF_HOST: DHCP_DISCOVERY.ip, CONF_PORT: 502},
    )
    config_entry.add_to_hass(hass)
    assert config_entry.unique_id is None

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=DHCP_DISCOVERY
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert config_entry.unique_id == "00:00:00:00:00:01"
    assert config_entry.data[CONF_HOST] == DHCP_DISCOVERY.ip


async def test_dhcp_keeps_existing_unique_id(hass: HomeAssistant) -> None:
    """Test DHCP discovery does not overwrite a different unique ID."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Stiebel Eltron",
        data={CONF_HOST: DHCP_DISCOVERY.ip, CONF_PORT: 502},
        unique_id="00:00:00:00:00:99",
    )
    config_entry.add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=DHCP_DISCOVERY
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert config_entry.unique_id == "00:00:00:00:00:99"


async def test_portless_entry_blocks_duplicate_user_flow(
    hass: HomeAssistant,
) -> None:
    """Test an entry stored without a port counts as the default port."""
    MockConfigEntry(
        domain=DOMAIN,
        title="Stiebel Eltron",
        data={CONF_HOST: USER_INPUT[CONF_HOST]},
    ).add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: USER_INPUT[CONF_HOST], CONF_PORT: 503}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_reconfigure_portless_entry_is_not_own_duplicate(
    hass: HomeAssistant,
) -> None:
    """Test reconfiguring a port-less entry to its own host and port works."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Stiebel Eltron",
        data={CONF_HOST: USER_INPUT[CONF_HOST]},
    )
    config_entry.add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_RECONFIGURE, "entry_id": config_entry.entry_id},
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert config_entry.data[CONF_PORT] == 502

    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    await hass.async_block_till_done()


async def test_dhcp_leaves_ambiguous_host_matches_alone(hass: HomeAssistant) -> None:
    """Two entries with the discovered IP get no MAC, the flow just aborts."""
    entries = [
        MockConfigEntry(
            domain=DOMAIN,
            title="Stiebel Eltron",
            data={CONF_HOST: DHCP_DISCOVERY.ip, CONF_PORT: port},
        )
        for port in (502, 503)
    ]
    for config_entry in entries:
        config_entry.add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=DHCP_DISCOVERY
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert [config_entry.unique_id for config_entry in entries] == [None, None]


async def test_reconfigure_onto_another_portless_entry_is_a_duplicate(
    hass: HomeAssistant,
) -> None:
    """A port-less entry blocks reconfiguring another entry onto its host."""
    other_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Stiebel Eltron",
        data={CONF_HOST: USER_INPUT[CONF_HOST]},
    )
    other_entry.add_to_hass(hass)
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Stiebel Eltron",
        data=RECONFIGURE_INPUT,
    )
    config_entry.add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_RECONFIGURE, "entry_id": config_entry.entry_id},
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert config_entry.data == RECONFIGURE_INPUT
