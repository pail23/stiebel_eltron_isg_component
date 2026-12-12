"""Shared checks for values read from the controller."""

from math import isfinite
from typing import TypeGuard

# Raw register values the controller sends for "no value": 0x8000 and its
# neighbours, signed and unsigned. The library decodes most of them to None,
# but not every one: a WPE-I without fan cooling reports the fancoil actual
# temperature as -32764, which arrives scaled as -3276.4. A WPM 3i also sends
# 0x9000 (-28672 signed, -2867.2 scaled) for parameters it does not use.
UNAVAILABLE_RAW = frozenset({28672, 32764, 32765, 32766, 32767, 32768})
# Scales the controllers use (documentation data types 6/8, 2 and 7).
REGISTER_SCALES = (1, 10, 100)


def is_finite_number(value: object) -> TypeGuard[int | float]:
    """Return True for a finite int or float that is not a bool.

    ``bool`` subclasses ``int``, and ``nan`` and ``inf`` are floats, so a plain
    ``isinstance`` check would let all three through as values.
    """
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and isfinite(value)
    )


def is_unavailable_marker(value: float) -> bool:
    """Return True if a decoded value is the controller's "no value" marker.

    Only the exact marker values count, at the register scales the
    controllers use. Unscaled positive values are left alone: energy counters
    are decoded from register pairs (low + high * 1000) and do reach 32767 kWh.
    """
    magnitude = abs(value)
    for scale in REGISTER_SCALES:
        if scale == 1 and value > 0:
            continue
        raw = magnitude * scale
        if round(raw) in UNAVAILABLE_RAW and abs(raw - round(raw)) < 1e-6:
            return True
    return False


def is_measurement(value: object) -> TypeGuard[int | float]:
    """Return True for a finite number that is not a "no value" marker."""
    return is_finite_number(value) and not is_unavailable_marker(value)


def valid_value(value: object) -> float | int | None:
    """Return a decoded register value, None if it is no measurement.

    A ``bool`` stays a value: the library decodes flags such as the fault
    status and the SG Ready inputs to ``bool``.
    """
    if isinstance(value, bool) or is_measurement(value):
        return value
    return None
