"""Tests for the register scan."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from modbus_connection import IllegalDataAddressError, ModbusConnectionError
from modbus_connection.mock import MockModbusConnection
from pystiebeleltron import ControllerModel
from pystiebeleltron.wpm3i import Wpm3iStiebelEltronAPI
import pytest

from custom_components.stiebel_eltron_isg.coordinator import ControllerFamily
from custom_components.stiebel_eltron_isg.scan import (
    MAX_REQUESTS,
    ScanMode,
    _gaps,
    _merge,
    _Reader,
    _Span,
    _web_matches,
    async_scan_registers,
)


def _coordinator(unit: object) -> SimpleNamespace:
    return SimpleNamespace(
        api=Wpm3iStiebelEltronAPI(unit),
        model=ControllerModel.WPM_3i,
        family=ControllerFamily.WPM_3I,
    )


async def test_scan_reads_known_ranges_and_matches_web_values(
    mock_modbus_connection: MockModbusConnection,
) -> None:
    """Every register is listed with its library field and web matches."""
    unit = mock_modbus_connection.for_unit(1)
    # documented 507 (wire 506): outside temperature, 4.5 °C at scale 0.1
    unit.input[506] = 45
    # documented 529 (wire 528): in a gap of the library ranges
    unit.input[528] = 1234
    # documented 503: the "not available" marker
    unit.input[502] = 0x8000

    result = await async_scan_registers(
        _coordinator(unit), {"outside_temperature": 4.5, "text": "x"}
    )

    rows = {(row["space"], row["address"]): row for row in result["registers"]}
    outside = rows[("input", 507)]
    assert outside["x0.1"] == 4.5
    assert outside["library"][0]["field"].endswith(".outside_temperature")
    assert rows[("input", 503)]["marker"] is True
    assert rows[("input", 503)]["x0.1"] is None
    # wire 528 lies in the gap 527..531 of the library ranges, so only a full
    # scan reads it
    assert ("input", 529) not in rows
    candidates = result["web_matches"]["outside_temperature"]["registers"]
    assert any(c["address"] == 507 and c["scale"] == 10 for c in candidates)
    assert "text" not in result["web_matches"]
    assert result["summary"]["failed_reads"] == 0

    full = await async_scan_registers(_coordinator(unit), None, ScanMode.FULL)
    unknown = {(row["space"], row["address"]) for row in full["not_read_by_library"]}
    assert ("input", 529) in unknown


async def test_scan_splits_refused_requests(
    mock_modbus_connection: MockModbusConnection,
) -> None:
    """A register the controller refuses does not hide its neighbours."""
    unit = mock_modbus_connection.for_unit(1)
    unit.input[506] = 45
    unit.fail_read(505, IllegalDataAddressError(), register_type="input")

    result = await async_scan_registers(_coordinator(unit), None)

    addresses = {(row["space"], row["wire"]) for row in result["registers"]}
    assert ("input", 504) in addresses
    assert ("input", 506) in addresses
    assert ("input", 505) not in addresses
    assert [
        (f["space"], f["from_address"], f["to_address"]) for f in result["failed_reads"]
    ] == [("input", 506, 506)]


def test_gaps_are_read_after_known_ranges_up_to_a_size() -> None:
    """Only gaps up to the given size are read, input before holding."""
    spans = [_Span("holding", 0, 5), _Span("input", 15, 20), _Span("input", 0, 10)]
    assert _merge(spans, 0)[0] == _Span("input", 0, 10)
    assert _gaps(spans, 10) == [_Span("input", 11, 14)]
    assert _gaps(spans, 3) == []


def test_web_matches_rank_exact_registers_and_library_values() -> None:
    """Exact matches come first, decoded library values are compared as well."""
    rows = [
        {
            "space": "input",
            "address": 1,
            "raw": 2,
            "signed": 2,
            "marker": False,
            "library": [{"field": "A.coarse", "value": 2}],
        },
        {
            "space": "input",
            "address": 2,
            "raw": 19,
            "signed": 19,
            "marker": False,
            "library": [{"field": "A.current", "value": 1.9}],
        },
        {
            "space": "input",
            "address": 3,
            "raw": 535,
            "signed": 535,
            "marker": False,
            "library": [{"field": "A.total", "value": 12535}],
        },
    ]
    matches = _web_matches({"current": 1.9, "total": 12535.0}, rows)
    first = matches["current"]["registers"][0]
    assert (first["address"], first["scale"], first["exact"]) == (2, 10, True)
    assert not any(match["exact"] for match in matches["current"]["registers"][1:])
    assert matches["total"]["registers"] == []
    assert matches["total"]["library_fields"] == ["A.total"]


async def test_scans_of_one_entry_run_one_after_the_other() -> None:
    """A second scan request waits until the first has finished."""
    import asyncio  # noqa: PLC0415
    from types import SimpleNamespace  # noqa: PLC0415
    from unittest.mock import patch  # noqa: PLC0415

    from custom_components.stiebel_eltron_isg.coordinator import (  # noqa: PLC0415
        StiebelEltronRuntimeData,
    )
    from custom_components.stiebel_eltron_isg.services import async_scan_entry  # noqa: PLC0415

    running = 0
    overlap = False

    async def _scan(*_args: object) -> dict:
        nonlocal running, overlap
        running += 1
        overlap = overlap or running > 1
        await asyncio.sleep(0.01)
        running -= 1
        return {}

    runtime = StiebelEltronRuntimeData.__new__(StiebelEltronRuntimeData)
    runtime.modbus = object()
    runtime.http = None
    runtime.register_scan = None
    runtime.scan_lock = asyncio.Lock()
    entry = SimpleNamespace(runtime_data=runtime, title="ISG")
    with patch(
        "custom_components.stiebel_eltron_isg.services.async_scan_registers", _scan
    ):
        await asyncio.gather(async_scan_entry(entry), async_scan_entry(entry))
    assert not overlap


async def test_scan_stops_reading_at_the_request_limit() -> None:
    """Past the request limit, chunks are reported instead of read."""
    reader = _Reader(MockModbusConnection().for_unit(1))
    reader.requests = MAX_REQUESTS

    assert await reader.read(_Span("input", 0, 9)) == {}
    assert reader.requests == MAX_REQUESTS
    assert reader.failed == [
        {"space": "input", "wire": 0, "count": 10, "error": "limit"}
    ]


async def test_scan_ends_on_a_lost_connection() -> None:
    """A transport error ends the scan instead of splitting every chunk."""
    unit = MockModbusConnection().for_unit(1)
    unit.read_input_registers = AsyncMock(side_effect=ModbusConnectionError("gone"))
    reader = _Reader(unit)

    with pytest.raises(ModbusConnectionError):
        await reader.read(_Span("input", 0, 99))

    assert reader.requests == 1
