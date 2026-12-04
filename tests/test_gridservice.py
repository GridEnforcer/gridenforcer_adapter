"""Tests for the grid-service provider contract."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta, tzinfo

import pytest

from gridenforcer_adapter import (
    AdapterData,
    AdapterType,
    BaseAdapter,
    GridServiceCapability,
    GridServiceCommand,
    GridServiceDirection,
    GridServiceProvider,
    GridServiceStatus,
    GridServiceTelemetry,
)

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


class _Provider(GridServiceProvider):
    def __init__(self) -> None:
        self.sent: list[Sequence[GridServiceTelemetry]] = []

    @property
    def provider_id(self) -> str:
        return "fake"

    @property
    def name(self) -> str:
        return "Fake"

    @property
    def status(self) -> GridServiceStatus:
        return GridServiceStatus.CONNECTED

    async def async_publish_telemetry(
        self, samples: Sequence[GridServiceTelemetry]
    ) -> None:
        self.sent.append(samples)


class _Adapter(BaseAdapter):
    @property
    def adapter_type(self) -> AdapterType:
        return AdapterType.STORAGE

    @property
    def name(self) -> str:
        return "Battery"

    async def async_update(self) -> AdapterData:
        return AdapterData(value=0.0, unit="kW", timestamp=NOW)


async def test_dispatch_without_handler_returns_false() -> None:
    """A command before the caller registers is reported as not taken."""
    provider = _Provider()
    command = GridServiceCommand(issued_at=NOW, direction=GridServiceDirection.UP)
    assert await provider.async_dispatch(command) is False


async def test_dispatch_reaches_handler_until_removed() -> None:
    """The registered handler gets every command; None removes it."""
    provider = _Provider()
    got: list[GridServiceCommand] = []

    async def handler(command: GridServiceCommand) -> None:
        got.append(command)

    provider.set_command_handler(handler)
    command = GridServiceCommand(
        issued_at=NOW,
        direction=GridServiceDirection.DOWN,
        power_w=2500.0,
        duration=timedelta(minutes=5),
        product="fcr-d-down",
    )
    assert await provider.async_dispatch(command) is True
    assert got == [command]

    provider.set_command_handler(None)
    assert await provider.async_dispatch(command) is False
    assert got == [command]


def test_handler_is_per_instance() -> None:
    """Registering on one provider leaves another without a handler."""
    first, second = _Provider(), _Provider()

    async def handler(command: GridServiceCommand) -> None:
        return None

    first.set_command_handler(handler)
    assert second._command_handler is None


def test_default_telemetry_interval_is_ten_seconds() -> None:
    """Batches go out every 10 s unless a provider says otherwise."""
    assert _Provider().telemetry_interval == timedelta(seconds=10)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"issued_at": NOW.replace(tzinfo=None)}, "timezone-aware"),
        ({"power_w": -1.0}, "magnitude"),
        ({"duration": timedelta(0)}, "positive"),
        ({"duration": timedelta(seconds=-1)}, "positive"),
        ({"power_w": float("nan")}, "finite"),
        ({"power_w": float("inf")}, "finite"),
    ],
)
def test_command_rejects_unsafe_values(kwargs: dict, message: str) -> None:
    """A naive timestamp, a signed power or a zero duration is refused."""
    args = {"issued_at": NOW, "direction": GridServiceDirection.UP} | kwargs
    with pytest.raises(ValueError, match=message):
        GridServiceCommand(**args)


def test_release_command_needs_no_power() -> None:
    """direction None is a return to baseline."""
    command = GridServiceCommand(issued_at=NOW, direction=None)
    assert command.power_w is None
    assert command.duration is None


def test_direction_values_are_stable() -> None:
    """The values cross module copies, so they are part of the contract."""
    assert GridServiceDirection.UP == "up"
    assert GridServiceDirection.DOWN == "down"


async def test_adapter_grid_service_state_default_is_noop() -> None:
    """An adapter that does not override the hook says it has no use for it."""
    adapter = _Adapter(hass=None, entry_id="test", config={})  # type: ignore[arg-type]
    assert await adapter.async_set_grid_service_state(GridServiceDirection.UP) is False
    assert await adapter.async_set_grid_service_state(None) is False


@pytest.mark.parametrize("power_w", [1000.0, -500.0, float("nan"), float("inf")])
def test_a_release_is_never_refused_and_drops_its_power(power_w: float) -> None:
    """A malformed power on a release must not keep an activation running."""
    command = GridServiceCommand(
        issued_at=NOW, direction=None, power_w=power_w, duration=timedelta(0)
    )
    assert command.direction is None
    assert command.power_w is None


def test_a_tzinfo_without_an_offset_counts_as_naive() -> None:
    class _NoOffset(tzinfo):
        def utcoffset(self, dt: datetime | None) -> timedelta | None:
            return None

    with pytest.raises(ValueError, match="timezone-aware"):
        GridServiceCommand(
            issued_at=NOW.replace(tzinfo=_NoOffset()),
            direction=GridServiceDirection.UP,
        )


def test_a_new_handler_replaces_the_old_one() -> None:
    provider = _Provider()

    async def first(command: GridServiceCommand) -> None:
        return None

    async def second(command: GridServiceCommand) -> None:
        return None

    provider.set_command_handler(first)
    provider.set_command_handler(second)
    assert provider._command_handler is second


async def test_a_handler_that_raises_does_not_reach_the_provider() -> None:
    """The provider's receive loop must survive to deliver the release."""
    provider = _Provider()

    async def handler(command: GridServiceCommand) -> None:
        raise RuntimeError("caller failed")

    provider.set_command_handler(handler)
    command = GridServiceCommand(issued_at=NOW, direction=GridServiceDirection.UP)
    assert await provider.async_dispatch(command) is False


def _telemetry(**overrides: object) -> GridServiceTelemetry:
    values: dict = {
        "timestamp": NOW,
        "measured_power_w": -1500.0,
        "baseline_power_w": 0.0,
        "power_up_w": 1000.0,
        "power_down_w": 2000.0,
        "energy_up_wh": 3000.0,
        "energy_down_wh": 4000.0,
    } | overrides
    return GridServiceTelemetry(**values)


def test_telemetry_accepts_a_signed_measured_power() -> None:
    assert _telemetry().measured_power_w == -1500.0


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"timestamp": NOW.replace(tzinfo=None)}, "timezone-aware"),
        ({"measured_power_w": float("nan")}, "finite"),
        ({"power_up_w": -1.0}, "magnitudes"),
        ({"energy_down_wh": -0.1}, "magnitudes"),
        ({"grid_frequency_hz": 0.0}, "grid_frequency_hz"),
        ({"grid_frequency_hz": float("nan")}, "grid_frequency_hz"),
        ({"grid_frequency_hz": float("inf")}, "grid_frequency_hz"),
        ({"power_down_w": -1.0}, "magnitudes"),
        ({"energy_up_wh": -1.0}, "magnitudes"),
        ({"soc_pct": 100.5}, "soc_pct"),
        ({"soc_pct": -1.0}, "soc_pct"),
        ({"grid_power_w": float("nan")}, "site values"),
        ({"battery_power_w": float("inf")}, "site values"),
        ({"pv_power_w": -1.0}, "pv_power_w"),
    ],
)
def test_telemetry_rejects_values_an_aggregator_would_misread(
    overrides: dict, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        _telemetry(**overrides)


def test_site_values_are_optional_and_signed_where_documented() -> None:
    """Grid import and export, and inverter in and out, both pass."""
    assert _telemetry().soc_pct is None
    sample = _telemetry(
        soc_pct=55.0,
        grid_power_w=-2000.0,
        pv_power_w=3000.0,
        inverter_power_w=-500.0,
        battery_power_w=-700.0,
    )
    assert sample.battery_power_w == -700.0
    assert sample.grid_power_w == -2000.0
    assert sample.inverter_power_w == -500.0


def test_a_capability_gives_its_power_per_direction() -> None:
    capability = GridServiceCapability(up_kw=3.0, down_kw=5.0)
    assert capability.power_kw(GridServiceDirection.UP) == 3.0
    assert capability.power_kw(GridServiceDirection.DOWN) == 5.0
    assert capability.reason is None


def test_an_unavailable_capability_is_zero_both_ways_with_a_reason() -> None:
    capability = GridServiceCapability.unavailable("no live session")
    assert (capability.up_kw, capability.down_kw) == (0.0, 0.0)
    assert capability.reason == "no live session"


@pytest.mark.parametrize("value", [-1.0, float("nan"), float("inf")])
def test_a_capability_refuses_a_power_the_caller_would_misread(value: float) -> None:
    with pytest.raises(ValueError, match="magnitudes"):
        GridServiceCapability(up_kw=value, down_kw=1.0)
    with pytest.raises(ValueError, match="magnitudes"):
        GridServiceCapability(up_kw=1.0, down_kw=value)
    with pytest.raises(ValueError, match="magnitudes"):
        GridServiceCapability(up_kw=1.0, down_kw=1.0, min_up_kw=value)
    with pytest.raises(ValueError, match="magnitudes"):
        GridServiceCapability(up_kw=1.0, down_kw=1.0, step_kw=value)


def test_a_minimum_above_the_power_is_refused() -> None:
    with pytest.raises(ValueError, match="minimum"):
        GridServiceCapability(up_kw=1.0, down_kw=5.0, min_up_kw=2.0)


def test_a_capability_gives_its_minimum_per_direction() -> None:
    capability = GridServiceCapability(
        up_kw=10.0, down_kw=11.0, min_up_kw=2.0, min_down_kw=1.4
    )
    assert capability.min_power_kw(GridServiceDirection.UP) == 2.0
    assert capability.min_power_kw(GridServiceDirection.DOWN) == 1.4


def test_an_adapter_that_cannot_be_controlled_takes_no_part() -> None:
    capability = _Adapter(hass=None, entry_id="e", config={}).grid_service_capability()
    assert capability == GridServiceCapability.unavailable("not controllable")


def test_a_capability_is_continuous_unless_it_names_a_step() -> None:
    assert GridServiceCapability(up_kw=1.0, down_kw=1.0).step_kw == 0.0
    assert GridServiceCapability(up_kw=9.0, down_kw=9.0, step_kw=1.0).step_kw == 1.0
