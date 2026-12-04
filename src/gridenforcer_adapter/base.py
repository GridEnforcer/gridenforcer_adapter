"""Base adapter interface for input sources."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any

from .gridservice import GridServiceCapability, GridServiceDirection


class AdapterType(Enum):
    """Types of input adapters."""

    GRID_PRICE = "grid_price"
    PRODUCTION = "production"
    CONSUMPTION = "consumption"
    STORAGE = "storage"
    METER = "meter"
    WEATHER = "weather"
    AGGREGATE = "aggregate"
    DEFERRABLE = "deferrable"
    CUSTOM = "custom"


class DeviceClass(Enum):
    """Device class for adapters — refines adapter_type.

    Allows downstream code (UI entities, planning engines) to
    distinguish between e.g. a home battery and an EV charger,
    both of which are STORAGE adapters.
    """

    HOME_BATTERY = "home_battery"
    EV_CHARGER = "ev_charger"
    SOLAR_INVERTER = "solar_inverter"
    GRID_METER = "grid_meter"
    LOAD_METER = "load_meter"
    HEAT_PUMP = "heat_pump"
    GENERIC = "generic"


class ValueType(Enum):
    """Typed tags for measurements an adapter reports."""

    # Power (instantaneous, kW)
    POWER = "power"
    GRID_POWER = "grid_power"
    GRID_IMPORT_POWER = "grid_import_power"
    GRID_EXPORT_POWER = "grid_export_power"
    LOAD_POWER = "load_power"
    BATTERY_POWER = "battery_power"
    CHARGE_POWER = "charge_power"
    DISCHARGE_POWER = "discharge_power"
    # Energy (cumulative, kWh)
    ENERGY_IMPORT = "energy_import"
    ENERGY_EXPORT = "energy_export"
    CAPACITY = "capacity"
    # State (dimensionless)
    SOC = "soc"
    # Price
    ENERGY_PRICE = "energy_price"
    # Forecast (time series)
    POWER_FORECAST = "power_forecast"
    PRICE_FORECAST = "price_forecast"
    # Limits (rated/configured, kW)
    MAX_CHARGE_POWER = "max_charge_power"
    MAX_DISCHARGE_POWER = "max_discharge_power"


class AdapterStatus(Enum):
    """Adapter status states."""

    INITIALIZING = "initializing"
    READY = "ready"
    UPDATING = "updating"
    ERROR = "error"
    DISABLED = "disabled"


@dataclass
class AdapterData:
    """Data returned by an adapter."""

    value: float | int | str | dict[str, Any]
    unit: str | None
    timestamp: datetime
    attributes: dict[str, Any] | None = None
    values: dict[ValueType, float | list[Any] | None] | None = None


class BaseAdapter(ABC):
    """Abstract base class for input adapters."""

    def __init__(
        self,
        hass,
        entry_id: str,
        config: dict[str, Any],
    ) -> None:
        """Initialize adapter."""
        self.hass = hass
        self.entry_id = entry_id
        self.config = config
        self._status = AdapterStatus.INITIALIZING
        self._last_error: str | None = None
        self._parent_id: str | None = None
        self._child_ids: list[str] = []

    @property
    @abstractmethod
    def adapter_type(self) -> AdapterType:
        """Return the adapter type."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Return human-readable adapter name."""

    @property
    def device_class(self) -> DeviceClass:
        """Return device class for this adapter.

        Override in subclasses to provide a more specific class.
        Default is GENERIC.
        """
        return DeviceClass.GENERIC

    @property
    def is_forecast_only(self) -> bool:
        """Whether this adapter only provides forecasts (no live measurement).

        Forecast-only adapters publish their forecast via attributes for the
        planner but their `value` is not a real-time measurement and must not
        be aggregated into the live system state (production / consumption /
        grid). Override to True in adapters whose source sensor is a forecast
        (e.g. PV forecast services, ML load forecasters).
        """
        return False

    @property
    def status(self) -> AdapterStatus:
        """Return current adapter status."""
        return self._status

    @property
    def last_error(self) -> str | None:
        """Return last error message if any."""
        return self._last_error

    @property
    def parent_id(self) -> str | None:
        """Return parent adapter ID if this is a child adapter."""
        return self._parent_id

    @property
    def child_ids(self) -> list[str]:
        """Return list of child adapter IDs."""
        return self._child_ids.copy()

    @property
    def is_parent(self) -> bool:
        """Check if this adapter has children."""
        return len(self._child_ids) > 0

    @property
    def is_child(self) -> bool:
        """Check if this adapter has a parent."""
        return self._parent_id is not None

    def set_parent(self, parent_id: str) -> None:
        """Set parent adapter ID."""
        self._parent_id = parent_id

    def add_child(self, child_id: str) -> None:
        """Add a child adapter ID."""
        if child_id not in self._child_ids:
            self._child_ids.append(child_id)

    def remove_child(self, child_id: str) -> None:
        """Remove a child adapter ID."""
        if child_id in self._child_ids:
            self._child_ids.remove(child_id)

    def get_hierarchy_info(self) -> dict[str, Any]:
        """Get hierarchy information."""
        return {
            "parent_id": self._parent_id,
            "child_ids": self._child_ids.copy(),
            "is_parent": self.is_parent,
            "is_child": self.is_child,
        }

    @abstractmethod
    async def async_update(self) -> AdapterData:
        """Fetch latest data from the source.

        Returns:
            AdapterData with current value

        Raises:
            AdapterError: If update fails
        """

    async def async_setup(self) -> bool:
        """Set up the adapter.

        Called once during initialization.
        Override to perform setup tasks.

        Returns:
            True if setup succeeded, False otherwise
        """
        self._status = AdapterStatus.READY
        return True

    async def async_teardown(self) -> None:  # noqa: B027
        """Clean up adapter resources.

        Called when integration is unloaded.
        Override to perform cleanup.
        """

    async def async_set_grid_export_limit_kw(self, limit_kw: float) -> bool:
        """Set a runtime cap on power exported to the grid (kW).

        The cap is plant-level — it gates the inverter's grid-out flow,
        not a single battery. Adapters that surface this control (an
        inverter / EMS knob like Sigen's ``grid_export_limitation``)
        override this method and write the value. Adapters without the
        capability return ``False``; the caller treats that as "this
        adapter can't honor the request" and moves on.

        Used as a runtime safety net to clamp grid export to 0 when the
        live sell price goes ≤ 0 (gridenforcer_core-xcm). EMHASS already
        plans around negative prices (sell-side floored at 0, PV
        curtailment is an LP variable), so this is purely a defensive
        check against reality drift.

        Args:
            limit_kw: Maximum grid-export power in kW. 0 = no export.

        Returns:
            True if the adapter accepted the cap, False if it lacks the
            capability or the write failed.
        """
        return False

    def grid_service_capability(self) -> GridServiceCapability:
        """What this device can do for a grid-service activation right now.

        An adapter that cannot be controlled takes no part; a controllable
        one takes part at its rated power (``ControllableAdapter``). Override
        where the device cannot follow an activation, or only one way, and
        say why in ``reason``. Called on every state update: read cached
        values only, never the device.
        """
        return GridServiceCapability.unavailable("not controllable")

    async def async_set_grid_service_state(
        self, direction: GridServiceDirection | None
    ) -> bool:
        """Receive whether a grid-service activation is live, and which way.

        The caller (gridenforcer_core) executes grid-service activations
        (FCR-D, mFRR, ...) itself and sends this when an activation starts,
        switches direction or ends, and when the adapter instance is
        replaced. An adapter with its own guards that would fight an
        activation (a SoC ceiling latch, a hold that releases on a native
        mode) stands them down while ``direction`` is not None.

        Store the value and return; do not write to the device inline and do
        not raise. Until the first call no activation is live.

        Args:
            direction: Direction of the live activation, or None when idle.

        Returns:
            True if the adapter acts on the state, False if it has no use for it.

        """
        return False

    async def async_set_soc_policy(self, min_soc: float, max_soc: float) -> bool:
        """Receive the SoC envelope the caller enforces on this battery.

        The caller (gridenforcer_core) owns the operator's SoC policy: the
        effective floor it holds the battery above and the ceiling it stops
        opportunistic charging at. It clamps its own commands to that band,
        but a hybrid inverter that is left in a native mode (self use,
        feed-in priority, an FCR-D market mode) charges and discharges on
        its own between commands. An adapter whose device has native SoC
        limits overrides this method and latches them, so the device stops
        at the same band without the caller in the loop.

        The contract, so every adapter behaves the same:

        - Store the policy and return. Do not write to the device inline and
          do not raise: the caller awaits this from its update cycle. Apply
          the stored values on the adapter's own write path, under its own
          write-rate guard.
        - The caller sends the pair when it changes, at startup and when the
          adapter instance is replaced; there is no periodic resend. Until
          the first call the adapter has no policy and must leave its native
          limits as they are.
        - Exemptions that only the adapter can see (an EPS / off-grid state,
          a live frequency-reserve activation) are the adapter's to apply.

        Args:
            min_soc: Effective floor as a fraction, 0.0-1.0.
            max_soc: Ceiling as a fraction, 0.0-1.0.

        Returns:
            True if the adapter uses the policy, False if it has no native
            SoC limits to latch it onto.
        """
        return False

    def validate_config(self) -> bool:
        """Validate adapter configuration.

        Override to add specific validation.

        Returns:
            True if config is valid
        """
        return True
