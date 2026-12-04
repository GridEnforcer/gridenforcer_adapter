"""Grid-service contracts: the provider's, and what each device can do.

A grid-service provider connects a site to a balancing-market aggregator
(FCR-D today, mFRR later). It is not a device adapter: commands flow from the
provider into the caller (gridenforcer_core), and telemetry flows from the
caller back out to the provider. The caller owns everything physical:
splitting a command across the site's batteries and EVs, clamping it to what
they can do, and returning to baseline when a command's duration runs out,
on its own clock and without the provider or the network.

What each device can do for an activation is the adapters' side of the
contract: every adapter answers ``grid_service_capability()`` with a
``GridServiceCapability``, and the caller splits a command across them.

The contract is per site. One provider instance serves one home; mapping the
home to an aggregator's asset is the provider's business.

Discovery: a provider integration stores its instance in
``hass.data[GRID_SERVICE_PROVIDERS_KEY][provider_key]`` and sends
``SIGNAL_GRID_SERVICE_PROVIDER_AVAILABLE`` with ``(provider_key, provider)``;
on unload it removes the entry and sends
``SIGNAL_GRID_SERVICE_PROVIDER_REMOVED`` with ``provider_key``. The caller
scans the dict once at startup for providers that loaded before it.

Sign convention: positive power is discharge (injection into the grid),
negative is charge, as in the aggregator APIs this contract is built for.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
import logging
import math
from typing import Final

GRID_SERVICE_PROVIDERS_KEY: Final = "gridenforcer_grid_service_providers"
SIGNAL_GRID_SERVICE_PROVIDER_AVAILABLE: Final = (
    "gridenforcer_core_grid_service_provider_available"
)
SIGNAL_GRID_SERVICE_PROVIDER_REMOVED: Final = (
    "gridenforcer_core_grid_service_provider_removed"
)

DEFAULT_TELEMETRY_INTERVAL: Final = timedelta(seconds=10)

_LOGGER = logging.getLogger(__name__)


class GridServiceDirection(StrEnum):
    """Direction of a grid-service activation."""

    DOWN = "down"
    """Frequency high: absorb more, so charge."""

    UP = "up"
    """Frequency low: inject more, so discharge."""


@dataclass(frozen=True, slots=True)
class GridServiceCapability:
    """What one device can do for a grid-service activation right now.

    Every adapter answers ``grid_service_capability()``. A storage adapter
    takes part by default, at its rated power; it overrides the method where
    its device cannot follow an activation (an EV without a live session, an
    inverter in islanded operation, a charger that can only start and stop).
    The caller applies the SoC end limits and the adapter's status on top.

    Attributes:
        up_kw: Discharge power in kW the device can run at during an
            activation (>= 0); 0 when it cannot discharge now.
        down_kw: Charge power in kW the device can run at during an
            activation (>= 0); 0 when it cannot charge now.
        reason: Why the device does not take part, or why only one way;
            None when nothing holds it back. For logs and sensors.
        min_up_kw: Lowest discharge power the device runs at (>= 0); a
            smaller share goes to other devices.
        min_down_kw: Lowest charge power the device runs at (>= 0).
        step_kw: The device applies power in whole steps of this size (an
            InfyPower charger in whole kW); 0 when it follows any value. The
            caller rounds such a device's share to whole steps and gives the
            remainder to the others.

    An adapter that cannot write as often as the caller re-asserts an
    activation paces its writes itself and says so in its own docs; the
    caller does not rely on a device following faster than every 2 s.

    """

    up_kw: float
    down_kw: float
    reason: str | None = None
    min_up_kw: float = 0.0
    min_down_kw: float = 0.0
    step_kw: float = 0.0

    def __post_init__(self) -> None:
        """Reject a power the caller would misread."""
        values = (
            self.up_kw,
            self.down_kw,
            self.min_up_kw,
            self.min_down_kw,
            self.step_kw,
        )
        if not all(math.isfinite(v) and v >= 0 for v in values):
            raise ValueError("powers are finite magnitudes (>= 0)")
        if self.min_up_kw > self.up_kw or self.min_down_kw > self.down_kw:
            raise ValueError("a minimum power cannot exceed the power")

    @classmethod
    def unavailable(cls, reason: str) -> GridServiceCapability:
        """A device that takes part in neither direction now."""
        return cls(up_kw=0.0, down_kw=0.0, reason=reason)

    def power_kw(self, direction: GridServiceDirection) -> float:
        """The power in kW the device can run at in ``direction``."""
        return self.up_kw if direction is GridServiceDirection.UP else self.down_kw

    def min_power_kw(self, direction: GridServiceDirection) -> float:
        """The lowest power in kW the device runs at in ``direction``."""
        if direction is GridServiceDirection.UP:
            return self.min_up_kw
        return self.min_down_kw


class GridServiceStatus(StrEnum):
    """Connection state a provider reports for its link to the aggregator."""

    CONNECTED = "connected"
    DEGRADED = "degraded"
    DISCONNECTED = "disconnected"


@dataclass(frozen=True, slots=True)
class GridServiceCommand:
    """One command from the aggregator, as the provider hands it to the caller.

    A command replaces the previous one. The caller keeps the command with the
    newest ``issued_at`` and ignores an older one that arrives late.

    Attributes:
        issued_at: When the aggregator issued the command (timezone-aware).
            A provider whose protocol carries no timestamp uses the time it
            received the command.
        direction: Direction of the activation, or None to return to baseline.
        power_w: Power in W on top of the baseline, as a magnitude in
            ``direction``. None means the full power the site has available in
            that direction (a binary activation). Dropped (set to None) when
            ``direction`` is None.
        duration: How long the command holds before the caller returns to
            baseline by itself. None holds until the next command.
        product: The market product, for logs and sensors (``fcr-d-up``).

    """

    issued_at: datetime
    direction: GridServiceDirection | None
    power_w: float | None = None
    duration: timedelta | None = None
    product: str = ""

    def __post_init__(self) -> None:
        """Reject values the caller could not execute safely.

        A release (``direction`` None) is never refused: its ``power_w`` is
        dropped, so a malformed power cannot keep an activation running.
        """
        if self.issued_at.utcoffset() is None:
            raise ValueError("issued_at must be timezone-aware")
        if self.direction is None:
            object.__setattr__(self, "power_w", None)
            return
        if self.power_w is not None and not math.isfinite(self.power_w):
            raise ValueError("power_w must be finite")
        if self.power_w is not None and self.power_w < 0:
            raise ValueError("power_w is a magnitude; the direction carries the sign")
        if self.duration is not None and self.duration <= timedelta(0):
            raise ValueError("duration must be positive")


@dataclass(frozen=True, slots=True)
class GridServiceTelemetry:
    """One telemetry sample for the site, sent from the caller to the provider.

    Attributes:
        timestamp: When the sample was taken (timezone-aware).
        measured_power_w: Power of the participating assets in W, positive
            for discharge.
        baseline_power_w: What that power would have been without an
            activation, in W, positive for discharge.
        power_up_w: Further discharge the site could add now, in W (>= 0).
        power_down_w: Further charge the site could add now, in W (>= 0).
        energy_up_wh: Energy available for discharge in Wh (>= 0).
        energy_down_wh: Energy available for charge in Wh (>= 0).
        grid_frequency_hz: Grid frequency when the site measures it.
        battery_power_w: Power of the home batteries alone in W, positive
            for discharge (``measured_power_w`` also counts EV chargers).
        soc_pct: State of charge of the home batteries, 0-100.
        grid_power_w: Power at the grid connection in W, positive for import.
        pv_power_w: Solar production in W (>= 0).
        inverter_power_w: AC power of the inverters in W, positive when they
            feed the AC side.

    The last five describe the site rather than the activation. Some
    aggregator protocols want them (the legacy Flower link); others forbid
    some of them (Flower's Bridge API never takes SoC), so a provider sends
    only what its protocol asks for. Each is None when the site cannot
    measure it.

    """

    timestamp: datetime
    measured_power_w: float
    baseline_power_w: float
    power_up_w: float
    power_down_w: float
    energy_up_wh: float
    energy_down_wh: float
    grid_frequency_hz: float | None = None
    battery_power_w: float | None = None
    soc_pct: float | None = None
    grid_power_w: float | None = None
    pv_power_w: float | None = None
    inverter_power_w: float | None = None

    def __post_init__(self) -> None:
        """Reject values an aggregator would misread."""
        if self.timestamp.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware")
        signed = (self.measured_power_w, self.baseline_power_w)
        magnitudes = (
            self.power_up_w,
            self.power_down_w,
            self.energy_up_wh,
            self.energy_down_wh,
        )
        if not all(math.isfinite(v) for v in (*signed, *magnitudes)):
            raise ValueError("telemetry values must be finite")
        if any(v < 0 for v in magnitudes):
            raise ValueError("power and energy up/down are magnitudes (>= 0)")
        if self.grid_frequency_hz is not None and not (
            math.isfinite(self.grid_frequency_hz) and self.grid_frequency_hz > 0
        ):
            raise ValueError("grid_frequency_hz must be a positive finite number")
        site = (
            self.battery_power_w,
            self.soc_pct,
            self.grid_power_w,
            self.pv_power_w,
            self.inverter_power_w,
        )
        if not all(v is None or math.isfinite(v) for v in site):
            raise ValueError("site values must be finite")
        if self.soc_pct is not None and not 0 <= self.soc_pct <= 100:
            raise ValueError("soc_pct must be within 0-100")
        if self.pv_power_w is not None and self.pv_power_w < 0:
            raise ValueError("pv_power_w is a magnitude (>= 0)")


GridServiceCommandHandler = Callable[[GridServiceCommand], Awaitable[None]]


class GridServiceProvider(ABC):
    """Base class for a grid-service provider.

    The caller registers one command handler with ``set_command_handler``;
    the provider calls ``async_dispatch`` for every command it receives. The
    caller sends telemetry with ``async_publish_telemetry`` every
    ``telemetry_interval``.
    """

    _command_handler: GridServiceCommandHandler | None = None

    @property
    @abstractmethod
    def provider_id(self) -> str:
        """Stable identifier of this provider instance."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable name, for logs and sensors."""

    @property
    @abstractmethod
    def status(self) -> GridServiceStatus:
        """State of the link to the aggregator."""

    @property
    def telemetry_interval(self) -> timedelta:
        """How often the caller sends a telemetry batch."""
        return DEFAULT_TELEMETRY_INTERVAL

    def set_command_handler(self, handler: GridServiceCommandHandler | None) -> None:
        """Register the caller's command handler, or remove it with None."""
        self._command_handler = handler

    async def async_dispatch(self, command: GridServiceCommand) -> bool:
        """Hand a command to the caller.

        Never raises: a failing handler is logged, so the provider's receive
        loop keeps delivering later commands, the release among them. The
        caller's handler should only record the command and return; the
        caller orders commands by ``issued_at``, not by arrival.

        Returns:
            True if a handler took the command, False if none is registered
            or the handler raised.

        """
        handler = self._command_handler
        if handler is None:
            return False
        try:
            await handler(command)
        except Exception:
            _LOGGER.exception("Grid-service command handler raised")
            return False
        return True

    @abstractmethod
    async def async_publish_telemetry(
        self, samples: Sequence[GridServiceTelemetry]
    ) -> None:
        """Send a batch of samples, oldest first, to the aggregator.

        Must not raise and must not block on the network for long: queue or
        drop the batch when the link is down. The caller does not retry.
        """
