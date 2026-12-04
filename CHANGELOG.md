# Changelog

## Unreleased

## 0.7.0

Grid services on every device: each adapter says what it can do for an activation, and controllable ones take part by default (gridenforcer_core ge-3ib4.12, operator decision 2026-12-04).

- Add `GridServiceCapability`: the discharge (`up_kw`) and charge (`down_kw`) power a device can run at during an activation right now, as magnitudes, the lowest power it runs at each way (`min_up_kw`, `min_down_kw`), the step it applies power in (`step_kw`, 0 when continuous; an InfyPower charger works in whole kW), and a `reason` when it takes no part or only one way. `unavailable(reason)` builds the zero case, `power_kw(direction)` and `min_power_kw(direction)` read one side; non-finite or negative powers, and a minimum above the power, are refused.
- Add `BaseAdapter.grid_service_capability()`. An adapter that cannot be controlled takes no part. `ControllableAdapter` takes part at its rated power (minimums from `rated_min_*`): charge always, discharge when it supports discharge, nothing while its power limits are not known yet; a rated power that is not a finite positive number (None and non-numbers included) counts as 0, so a bad read never raises. An adapter overrides it where its device cannot follow an activation (an EV without a live session, an inverter in islanded operation, a start/stop-only charger). Called on every state update, so it reads cached values only.
- This is to replace the loose `fcr_capable` / `fcr_max_charge_kw` / `fcr_max_discharge_kw` attributes. Keep publishing them until gridenforcer_core reads the capability instead (same bead); Core keeps its islanded (`eps`) and SoC end-limit checks on top. Refs ge-3ib4.12.

## 0.6.0

Lets a grid-service provider send the site values an aggregator protocol asks for (gridenforcer_core ge-3ib4.3).

- Add optional `battery_power_w` (home batteries alone, + discharge), `soc_pct`, `grid_power_w` (+ import), `pv_power_w` and `inverter_power_w` (+ feeding the AC side) to `GridServiceTelemetry`, None when the site cannot measure them. The legacy Flower link sends battery, inverter, grid and PV power and SoC every second; Flower's Bridge API never takes SoC, so each provider sends only what its protocol wants. Validated: finite, SoC within 0-100, PV >= 0. Refs ge-3ib4.3.

## 0.5.0

Adds the grid-service provider contract, so a balancing-market aggregator (FCR-D today, mFRR later) reaches gridenforcer_core through one interface whatever its protocol (gridenforcer_core ge-3ib4.1).

- Add `GridServiceProvider`, a base class that is not an `AdapterType`: commands flow from the provider into the caller and telemetry flows back out. The provider calls `async_dispatch(GridServiceCommand)` and the caller registers itself with `set_command_handler`; the caller sends batches of `GridServiceTelemetry` to `async_publish_telemetry` every `telemetry_interval` (10 s by default). The contract is per site, positive power is discharge, and the caller owns allocation, clamping and returning to baseline when a command's `duration` runs out. Discovery uses `hass.data[GRID_SERVICE_PROVIDERS_KEY]` and the `SIGNAL_GRID_SERVICE_PROVIDER_AVAILABLE` / `_REMOVED` signals.
- Add `GridServiceCommand` (`issued_at`, `direction`, `power_w` as a magnitude or None for full power, `duration`, `product`), which refuses a naive timestamp, a signed or non-finite power and a non-positive duration; `GridServiceTelemetry`, which refuses a naive timestamp, non-finite values and negative up/down magnitudes; `async_dispatch` never raises (a failing handler is logged and reported as not taken); plus `GridServiceDirection` and `GridServiceStatus`.
- Add `BaseAdapter.async_set_grid_service_state(direction) -> bool`, a default no-op returning `False`. The caller sends it when an activation starts, switches or ends, so an adapter can stand down guards that would fight the activation without reading a provider's entities. Refs ge-3ib4.1, ge-zjxt.

## 0.4.0

Lets the caller hand a battery adapter the SoC envelope it enforces, so a hybrid inverter left in a native mode stops at the same band (gridenforcer_core ge-o2v6).

- Add `BaseAdapter.async_set_soc_policy(min_soc: float, max_soc: float) -> bool`, a default no-op that returns `False`. gridenforcer_core clamps its own commands to the operator's SoC band, but an inverter in self use or a market mode charges between commands, which is how Utegård's Solax reached 97 % against a 90 % ceiling. An adapter with native SoC limits overrides the method, stores the pair and applies it on its own write path; the docstring pins the contract (fractions 0-1, store only and never raise, sent on change / startup / instance replacement, inactive until the first call). Refs ge-o2v6, ge-avq9.

## 0.3.0

Gives a near-zero hold an explicit direction, so a caller at a SoC floor can say which side to hold on instead of encoding it as a magnitude that collides with an adapter's own minimum-power constant (gridenforcer_core ge-7yhs).

- Add `hold_side: HoldSide | None` keyword-only argument to `ControllableAdapter.async_set_power()`, and export the new `HoldSide = Literal["charge", "discharge"]` type. A near-zero target is a *hold*, and a hold was direction-less at this interface: the caller passes one signed number, so an adapter that keeps a session alive with a small trickle had to infer the side from its own session history. That inference is wrong at a SoC floor, where the last real command was a discharge but holding on the discharge side drains the pack further. Callers now state the side instead of encoding it as a magnitude — gridenforcer_core previously had to send +0.1 kW purely because that was the smallest value the InfyPower adapter would still route down its charge path, which tied the two repos' constants together (`FLOOR_HOLD_CHARGE_KW == MIN_POWER_KW == 0.1`) and silently disabled that adapter's keep-alive pulse. Default is `None`, which leaves the choice to the adapter and is correct for every device whose hold has no direction. Refs ge-7yhs, ge-cgon.

## 0.2.0

First tagged release. Pins the protocol contract so downstream repos can depend on a stable tag instead of `main` (gridenforcer_core ge-awz).

- **`BaseAdapter.async_set_grid_export_limit_kw(limit_kw: float) -> bool`.** New default-no-op method on the base contract. Adapters that surface an inverter / EMS knob capping the plant's runtime grid out-flow (e.g. Sigen's `number.sigen_plant_grid_export_limitation`) override this and write the value; adapters without the capability return `False` and the caller treats that as "this adapter can't honor the cap" and moves on. Used by gridenforcer_core-xcm as a runtime safety net to clamp grid export to 0 when the live sell price is ≤ 0 — EMHASS already plans correctly around negative prices (floors `prod_price_forecast` at 0, models PV curtailment as an LP slack), so this is purely a defensive check against reality drift. New test in `tests/test_base.py` pins the default-no-op contract.

- Add `BaseAdapter.is_forecast_only` property (default `False`) so adapters wrapping forecast sensors can opt out of live-state aggregation while still publishing planning attributes
- Add `intent: IntentType | None` keyword-only argument to `ControllableAdapter.async_set_power()` so adapters can branch on the planner's strategic intent (`SELF_CONSUME`, `GRID_CHARGE`, `HOLD`, …) instead of inferring direction from the kW sign — e.g. picking a hybrid-inverter mode that differs between self-consume and grid-charge at identical kW, or republishing the intent on a status sensor. Default is `None` for adapters that don't care; `async_stop()` forwards `IntentType.HOLD`.
- Add `IntentType` enum (`HOLD`, `SELF_CONSUME`, `SELF_DISCHARGE`, `GRID_CHARGE`, `GRID_DISCHARGE`) plus `GRID_DEADBAND_KW` / `BATTERY_DEADBAND_KW` constants for shared use between planning and execution
- Add `force: bool = False` kwarg to `ControllableAdapter.async_set_power` so callers can request a bypass of adapter-level session-state preflight checks
- Add VerificationResult + `async_verify_last_command` default on ControllableAdapter for deferred post-command power checks
- Add PRD.md and update Definition of Done in CLAUDE.md
- Add DeferrableLoadAdapter, DEFERRABLE type, and HEAT_PUMP device class
- Add typed values (ValueType enum) to AdapterData
- Add METER adapter type with GRID_METER and LOAD_METER device classes
- Add AggregateConstraintAdapter base class
- Initial adapter base classes (BaseAdapter, ControllableAdapter, AdapterType, DeviceClass)
