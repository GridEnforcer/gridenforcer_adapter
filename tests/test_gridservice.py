"""Tests for the grid-service provider contract."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import pytest

from gridenforcer_adapter import (
    AdapterData,
    AdapterType,
    BaseAdapter,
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
