"""Read every Modbus register of the ISG once and compare it with the web interface.

This is a debugging aid. The regular poll only reads the registers the library
knows; a scan reads whole register blocks, shows what each address holds, and
lists for every web interface value the registers that hold the same number.
That is how a value the web interface shows can be found on Modbus, and how a
pairing in ``value_sources.py`` can be checked against a real device.

Addresses are given twice: ``address`` as in the Stiebel Eltron Modbus
documentation (one-based) and ``wire`` as sent on the wire and used by the
library (zero-based).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
import logging
from time import monotonic
from typing import TYPE_CHECKING, Any

from modbus_connection import ModbusExceptionError
from modbus_connection.cli_helper import group_rows
from modbus_connection.model import Component

from .values import REGISTER_SCALES, UNAVAILABLE_RAW, is_finite_number

if TYPE_CHECKING:
    from modbus_connection import ModbusUnit

    from .coordinator import StiebelEltronDataCoordinator

_LOGGER = logging.getLogger(__name__)

# Registers per request. A request that fails is split in halves, so a block
# with gaps the controller refuses still yields every register it serves.
CHUNK_SIZE = 25
# Upper bound of Modbus requests per scan, so a misbehaving ISG cannot keep
# the scan (and the shared connection) busy for long. The known ranges are
# read first, so a scan that reaches the bound only misses gap registers.
MAX_REQUESTS = 1500
# Gaps between library ranges up to this size are read as well in full mode.
# The ISG refuses every request touching an address it does not serve, so
# each refused gap register costs its own request.
MAX_GAP = 32
# Input registers first: they hold the measurements the web interface shows.
_SPACE_ORDER = {"input": 0, "holding": 1}


class ScanMode(StrEnum):
    """Which registers a scan reads."""

    # the ranges the library declares for this controller family
    KNOWN = "known"
    # those ranges and the gaps between them, to find undocumented registers
    FULL = "full"


@dataclass(frozen=True)
class _Span:
    space: str
    start: int
    end: int  # inclusive


def _library_ranges(api: object) -> list[_Span]:
    """Return the register ranges the library declares, per address space."""
    spans: set[_Span] = set()
    for component in _components(api):
        cls = type(component)
        space = getattr(cls, "register_space", None)
        for start, end in getattr(cls, "register_ranges", None) or ():
            if space in ("input", "holding"):
                spans.add(_Span(space, start, end))
    return sorted(spans, key=_order)


def _order(span: _Span) -> tuple[int, int]:
    return (_SPACE_ORDER.get(span.space, 2), span.start)


def _gaps(known: list[_Span], max_gap: int) -> list[_Span]:
    """Return the gaps of at most ``max_gap`` registers between known spans."""
    gaps: list[_Span] = []
    merged = _merge(known, 0)
    for before, after in zip(merged, merged[1:], strict=False):
        size = after.start - before.end - 1
        if before.space == after.space and 0 < size <= max_gap:
            gaps.append(_Span(before.space, before.end + 1, after.start - 1))
    return gaps


def _failed_ranges(failed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Join refused single addresses into ranges of documented addresses."""
    ranges: list[dict[str, Any]] = []
    for item in sorted(failed, key=lambda item: (item["space"], item["wire"])):
        first = item["wire"] + 1
        last = first + item["count"] - 1
        previous = ranges[-1] if ranges else None
        if (
            previous is not None
            and previous["space"] == item["space"]
            and previous["error"] == item["error"]
            and previous["to_address"] == first - 1
        ):
            previous["to_address"] = last
        else:
            ranges.append({
                "space": item["space"],
                "from_address": first,
                "to_address": last,
                "error": item["error"],
            })
    return ranges


def _merge(spans: Iterable[_Span], max_gap: int) -> list[_Span]:
    """Merge overlapping spans, and spans whose gap is at most ``max_gap``."""
    merged: list[_Span] = []
    for span in sorted(spans, key=_order):
        last = merged[-1] if merged else None
        if (
            last is not None
            and last.space == span.space
            and span.start <= last.end + 1 + max_gap
        ):
            merged[-1] = _Span(span.space, last.start, max(last.end, span.end))
        else:
            merged.append(span)
    return merged


def _components(api: object) -> list[Component]:
    """Return every component of the library client, repeating groups included."""
    found: list[Component] = []
    pending = [value for value in vars(api).values() if isinstance(value, Component)]
    while pending:
        component = pending.pop(0)
        found.append(component)
        for _name, instances in group_rows(component):
            pending.extend(instances)
    return found


def _field_map(api: object) -> dict[tuple[str, int], list[dict[str, Any]]]:
    """Return which library fields read each (space, wire address)."""
    fields: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for component in _components(api):
        name = type(component).__name__
        for field_name, resolved in component.resolved_fields.items():
            if resolved.space not in ("input", "holding"):
                continue
            value = getattr(component, field_name, None)
            for offset in range(resolved.count):
                fields.setdefault(
                    (resolved.space, resolved.address + offset), []
                ).append({
                    "field": f"{name}.{field_name}",
                    "part": offset if resolved.count > 1 else None,
                    "value": value if _is_plain(value) else str(value),
                })
    return fields


def _is_plain(value: Any) -> bool:
    return value is None or isinstance(value, (bool, int, float, str))


def _signed(raw: int) -> int:
    return raw - 0x10000 if raw >= 0x8000 else raw


class _Reader:
    """Read a span in chunks, splitting chunks the controller refuses."""

    def __init__(self, unit: ModbusUnit) -> None:
        self._unit = unit
        self.requests = 0
        self.failed: list[dict[str, Any]] = []

    def _read_fn(self, space: str) -> Callable[[int, int], Awaitable[list[int]]]:
        if space == "holding":
            return self._unit.read_holding_registers
        return self._unit.read_input_registers

    async def read(self, span: _Span) -> dict[int, int]:
        values: dict[int, int] = {}
        for start in range(span.start, span.end + 1, CHUNK_SIZE):
            count = min(CHUNK_SIZE, span.end + 1 - start)
            await self._read_chunk(span.space, start, count, values)
        return values

    async def _read_chunk(
        self, space: str, start: int, count: int, values: dict[int, int]
    ) -> None:
        if self.requests >= MAX_REQUESTS:
            self.failed.append({
                "space": space,
                "wire": start,
                "count": count,
                "error": "limit",
            })
            return
        self.requests += 1
        try:
            registers = await self._read_fn(space)(start, count)
        except ModbusExceptionError as err:
            # The controller refused part of the chunk: narrow it down. Any
            # other error (connection lost, timeout) ends the scan instead
            # of running through every remaining request.
            if count == 1:
                self.failed.append({
                    "space": space,
                    "wire": start,
                    "count": 1,
                    "error": type(err).__name__,
                })
                return
            half = count // 2
            await self._read_chunk(space, start, half, values)
            await self._read_chunk(space, start + half, count - half, values)
            return
        for offset, raw in enumerate(registers[:count]):
            values[start + offset] = raw


def _register_rows(
    space: str,
    values: dict[int, int],
    fields: dict[tuple[str, int], list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    rows = []
    for wire, raw in sorted(values.items()):
        signed = _signed(raw)
        marker = abs(signed) in UNAVAILABLE_RAW
        rows.append({
            "space": space,
            "address": wire + 1,
            "wire": wire,
            "raw": raw,
            "signed": signed,
            "x0.1": None if marker else round(signed / 10, 1),
            "x0.01": None if marker else round(signed / 100, 2),
            "marker": marker,
            "library": fields.get((space, wire), []),
        })
    return rows


def _web_matches(
    web_data: dict[str, Any], rows: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """Return, per numeric web value, the registers that hold the same number.

    A register matches at a scale when the raw value divided by the scale is
    within half a step of the web value, the step being the coarser of the
    register's resolution and the web value's last decimal. A match at full
    precision (the register shows every decimal the web value has) is
    ``exact``; exact matches are listed first. Zero is left out, since most
    empty registers are zero and would all match.
    """
    matches: dict[str, dict[str, Any]] = {}
    for key, value in sorted(web_data.items()):
        if not is_finite_number(value) or value == 0:
            continue
        decimals = _decimals(value)
        candidates = []
        for row in rows:
            if row["marker"]:
                continue
            for scale in REGISTER_SCALES:
                step = max(1 / scale, 10.0**-decimals)
                for number in {row["raw"], row["signed"]}:
                    scaled = number / scale
                    if abs(scaled - value) <= step / 2 + 1e-9:
                        candidates.append({
                            "space": row["space"],
                            "address": row["address"],
                            "scale": scale,
                            "value": scaled,
                            "exact": 10.0**-decimals >= 1 / scale
                            and abs(scaled - value) < 1e-9,
                            "library": [item["field"] for item in row["library"]],
                        })
                        break
        candidates.sort(key=lambda match: not match["exact"])
        matches[key] = {
            "web_value": value,
            "registers": candidates,
            "library_fields": _library_matches(value, rows),
        }
    return matches


def _library_matches(value: float, rows: list[dict[str, Any]]) -> list[str]:
    """Return library fields whose decoded value equals a web value.

    This finds values spread over several registers, such as the energy
    totals the library sums as ``low + high * 1000``.
    """
    tolerance = max(10.0 ** -_decimals(value) / 2, abs(value) * 0.001)
    found: set[str] = set()
    for row in rows:
        for item in row["library"]:
            decoded = item["value"]
            if (
                isinstance(decoded, (int, float))
                and not isinstance(decoded, bool)
                and abs(decoded - value) <= tolerance
            ):
                found.add(item["field"])
    return sorted(found)


def _decimals(value: float) -> int:
    """Return the number of decimals a web value is shown with (at most 3)."""
    for decimals in range(4):
        if abs(round(value, decimals) - value) < 1e-9:
            return decimals
    return 3


async def async_scan_registers(
    coordinator: StiebelEltronDataCoordinator,
    web_data: dict[str, Any] | None,
    mode: ScanMode = ScanMode.KNOWN,
) -> dict[str, Any]:
    """Read the register blocks of the controller and compare them with the web."""
    api = coordinator.api
    components = _components(api)
    if not components:
        return {"error": "no library components"}
    unit = components[0].modbus_unit
    known = _merge(_library_ranges(api), 0)
    gaps = _gaps(known, MAX_GAP) if mode is ScanMode.FULL else []
    spans = [*known, *gaps]
    fields = _field_map(api)
    reader = _Reader(unit)
    started = monotonic()
    rows: list[dict[str, Any]] = []
    for span in spans:
        rows.extend(_register_rows(span.space, await reader.read(span), fields))
    rows.sort(key=lambda row: (_SPACE_ORDER.get(row["space"], 2), row["wire"]))
    _LOGGER.debug(
        "Register scan of %s: %d registers in %d requests",
        coordinator.model.name,
        len(rows),
        reader.requests,
    )
    with_value = [row for row in rows if not row["marker"] and row["raw"] != 0]
    unknown = [row for row in with_value if not row["library"]]
    return {
        "time": datetime.now(UTC).isoformat(),
        "model": coordinator.model.name,
        "family": coordinator.family.value,
        "mode": mode.value,
        "ranges": [
            {
                "space": span.space,
                "from_address": span.start + 1,
                "to_address": span.end + 1,
            }
            for span in sorted(spans, key=_order)
        ],
        "summary": {
            "seconds": round(monotonic() - started, 1),
            "requests": reader.requests,
            "registers_read": len(rows),
            "registers_with_value": len(with_value),
            "markers": sum(row["marker"] for row in rows),
            "not_read_by_library": len(unknown),
            "failed_reads": len(reader.failed),
        },
        "not_read_by_library": unknown,
        "web_matches": _web_matches(web_data or {}, with_value),
        "failed_reads": _failed_ranges(reader.failed),
        "registers": rows,
    }
