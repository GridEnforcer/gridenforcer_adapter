"""GridEnforcer adapter base classes for Home Assistant integrations.

This package provides the base adapter interface for energy management integrations
in Home Assistant. It defines a common contract for data sources (grid prices,
production, consumption, storage, etc.) that can be used by decision engines.

Example usage:
    from gridenforcer_adapter import BaseAdapter, AdapterData, AdapterType

    class MyCustomAdapter(BaseAdapter):
        @property
        def adapter_type(self) -> AdapterType:
            return AdapterType.CUSTOM

        @property
        def name(self) -> str:
            return "My Custom Adapter"

        async def async_update(self) -> AdapterData:
            # Fetch data from your source
            return AdapterData(
                value=42.0,
                unit="kWh",
                timestamp=datetime.now(),
            )
"""

from .aggregate import AggregateConstraintAdapter
from .base import (
    AdapterData,
    AdapterStatus,
    AdapterType,
    BaseAdapter,
    DeviceClass,
    ValueType,
)
from .controllable import (
    ControllableAdapter,
    HoldSide,
    PowerCapabilities,
    PowerCommandResult,
    VerificationResult,
    VerificationState,
)
from .deferrable import DeferrableLoadAdapter
from .gridservice import (
    DEFAULT_TELEMETRY_INTERVAL,
    GRID_SERVICE_PROVIDERS_KEY,
    SIGNAL_GRID_SERVICE_PROVIDER_AVAILABLE,
    SIGNAL_GRID_SERVICE_PROVIDER_REMOVED,
    GridServiceCapability,
    GridServiceCommand,
    GridServiceCommandHandler,
    GridServiceDirection,
    GridServiceProvider,
    GridServiceStatus,
    GridServiceTelemetry,
)
from .intent import BATTERY_DEADBAND_KW, GRID_DEADBAND_KW, IntentType

__version__ = "0.7.0"
__all__ = [
    "BATTERY_DEADBAND_KW",
    "DEFAULT_TELEMETRY_INTERVAL",
    "GRID_DEADBAND_KW",
    "GRID_SERVICE_PROVIDERS_KEY",
    "SIGNAL_GRID_SERVICE_PROVIDER_AVAILABLE",
    "SIGNAL_GRID_SERVICE_PROVIDER_REMOVED",
    "AdapterData",
    "AdapterStatus",
    "AdapterType",
    "AggregateConstraintAdapter",
    "BaseAdapter",
    "ControllableAdapter",
    "DeferrableLoadAdapter",
    "DeviceClass",
    "GridServiceCapability",
    "GridServiceCommand",
    "GridServiceCommandHandler",
    "GridServiceDirection",
    "GridServiceProvider",
    "GridServiceStatus",
    "GridServiceTelemetry",
    "HoldSide",
    "IntentType",
    "PowerCapabilities",
    "PowerCommandResult",
    "ValueType",
    "VerificationResult",
    "VerificationState",
]
