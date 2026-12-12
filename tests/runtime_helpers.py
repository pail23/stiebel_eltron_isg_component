"""Build the runtime data of a config entry in tests."""

from types import SimpleNamespace
from typing import Any

from custom_components.stiebel_eltron_isg.coordinator import (
    StiebelEltronDataCoordinator,
    StiebelEltronRuntimeData,
)

# What the platforms read from every coordinator, for a plant with a single
# heat pump that can cool and heats hot water.
_COORDINATOR_DEFAULTS: dict[str, Any] = {
    "can_cool": True,
    "has_dhw": True,
    "is_cascade": False,
    "key_has_value": lambda _key: None,
}


def modbus_runtime(**kwargs: Any) -> StiebelEltronRuntimeData:
    """Return runtime data whose Modbus coordinator is a namespace of kwargs."""
    coordinator = SimpleNamespace(
        **(_COORDINATOR_DEFAULTS | {"registers": {}} | kwargs)
    )
    return StiebelEltronRuntimeData(modbus=coordinator)


def runtime_of(coordinator: Any) -> StiebelEltronRuntimeData:
    """Return runtime data reading Modbus through ``coordinator``, no web.

    A namespace or other stand-in gets what the platforms read from every
    coordinator, unless the test set it.
    """
    if not isinstance(coordinator, StiebelEltronDataCoordinator):
        for name, value in (_COORDINATOR_DEFAULTS | {"registers": {}}).items():
            if not hasattr(coordinator, name):
                setattr(coordinator, name, value)
    return StiebelEltronRuntimeData(modbus=coordinator)
