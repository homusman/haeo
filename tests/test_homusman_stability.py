"""Regression tests for the independent Homusman fork's plan acceptance model."""
import sys
import importlib
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest

# The LP model is standalone. Avoid importing the HA integration's __init__
# in this fast numeric test environment, which has no Home Assistant runtime.
package = ModuleType("custom_components.haeo_homusman")
package.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components" / "haeo_homusman")]
sys.modules.setdefault("custom_components.haeo_homusman", package)
coordinator = ModuleType("custom_components.haeo_homusman.coordinator")
coordinator.__path__ = [str(Path(package.__path__[0]) / "coordinator")]
sys.modules.setdefault("custom_components.haeo_homusman.coordinator", coordinator)


plan_acceptance = importlib.import_module("custom_components.haeo_homusman.coordinator.plan_acceptance")
BenefitDiscount = plan_acceptance.BenefitDiscount
benefit_discount = plan_acceptance.benefit_discount
PolicyPricing = importlib.import_module(
    "custom_components.haeo_homusman.core.model.elements.policy_pricing"
).PolicyPricing
from custom_components.haeo_homusman.core.model import Network
from custom_components.haeo_homusman.core.model.elements import (
    MODEL_ELEMENT_TYPE_BATTERY,
    MODEL_ELEMENT_TYPE_CONNECTION,
    MODEL_ELEMENT_TYPE_NODE,
)


def make_battery_network(periods=(1.0,), initial_charge=5.0, capacity=10.0, connected=False, **battery_settings):
    network = Network(name="stability", periods=np.array(periods))
    network.add({
        "element_type": MODEL_ELEMENT_TYPE_BATTERY,
        "name": "battery", "capacity": capacity, "initial_charge": initial_charge,
        **battery_settings,
    })
    network.add({
        "element_type": MODEL_ELEMENT_TYPE_NODE,
        "name": "grid", "is_source": not connected, "is_sink": not connected,
    })
    network.add({
        "element_type": MODEL_ELEMENT_TYPE_CONNECTION,
        "name": "battery:discharge",
        "source": "battery", "target": "grid", "tags": {1},
        "segments": {
            "power_limit": {"segment_type": "power_limit", "max_power": 5.0},
            "pricing": {"segment_type": "pricing", "price": -0.01},
        },
    })
    network.add({
        "element_type": MODEL_ELEMENT_TYPE_CONNECTION,
        "name": "battery:charge",
        "source": "grid", "target": "battery", "tags": {1},
        "segments": {
            "power_limit": {"segment_type": "power_limit", "max_power": 5.0},
            "pricing": {"segment_type": "pricing", "price": 0.01},
        },
    })
    return network


def test_incumbent_values_the_cost_of_holding_current_power() -> None:
    candidate = make_battery_network()
    incumbent = make_battery_network()
    cost = candidate.optimize()
    assert candidate.action_snapshot()["battery:discharge"][0] == pytest.approx(5.0)
    assert incumbent.optimize_incumbent({"battery:discharge": (0.0,), "battery:charge": (0.0,)}) - cost == pytest.approx(0.05)
    assert incumbent.action_snapshot()["battery:discharge"][0] == pytest.approx(0.0)


def test_gate_identifies_soc_penalty_as_decisive(monkeypatch) -> None:
    from custom_components.haeo_homusman.coordinator import plan_acceptance

    settings = {"min_charge": 5.0, "charge_limit_cost": 10.0}
    candidate = make_battery_network(**settings)
    monkeypatch.setattr(plan_acceptance, "build_network", lambda *a, **kw: make_battery_network(**settings))
    cost = candidate.optimize()
    boundaries = (0.0, 3600.0)
    result = plan_acceptance.assess_plan(
        {}, (3600.0,), boundaries, candidate.action_snapshot(), cost, boundaries,
        {"battery:discharge": (0.1,), "battery:charge": (0.0,)}, 0.02, candidate,
    )
    assert result.reason == "soc_limit_penalty"
    assert result.continuation is None
    assert result.benefit == pytest.approx(0.999)


def test_gate_scores_can_discount_terminal_energy_without_changing_the_solve(monkeypatch) -> None:
    from custom_components.haeo_homusman.coordinator import plan_acceptance

    candidate = make_battery_network(periods=(48.0,), capacity=5.0)
    incumbent = make_battery_network(periods=(48.0,), capacity=5.0)
    candidate.elements["battery"].salvage_value = 0.07
    incumbent.elements["battery"].salvage_value = 0.07
    monkeypatch.setattr(plan_acceptance, "build_network", lambda *args, **kwargs: incumbent)
    raw_cost = candidate.optimize()
    assert raw_cost == pytest.approx(-0.35)
    actions = candidate.action_snapshot()
    end = 48 * 3600
    result = plan_acceptance.assess_plan(
        {}, (end,), (0.0, end), actions, raw_cost, (0.0, end),
        {"battery:discharge": (0.1,), "battery:charge": (0.0,)}, 0.02,
        candidate, plan_acceptance.tariff_weights({
            "forecast_confidence_enabled": True, "confidence_floor": 0.0,
            "confidence_midpoint_hours": 6.0, "confidence_width_hours": 2.0,
        }),
    )
    assert result.incumbent_cost - raw_cost == pytest.approx(0.288)
    assert result.reason == "below_threshold"
    assert result.benefit == pytest.approx(-0.048, abs=0.01)
    assert "battery terminal energy" not in (result.benefit_drivers or "")
    assert candidate.action_snapshot() == actions


def test_incumbent_does_not_relax_an_impossible_action() -> None:
    from custom_components.haeo_homusman.core.model.infeasibility import InfeasibleError

    with pytest.raises(InfeasibleError):
        make_battery_network().optimize_incumbent({"battery:discharge": (6.0,), "battery:charge": (0.0,)})


def test_elapsed_interval_would_double_count_discharge() -> None:
    from custom_components.haeo_homusman.core.model.infeasibility import InfeasibleError

    actions = {"battery:discharge": (5.0,), "battery:charge": (0.0,)}
    with pytest.raises(InfeasibleError):
        make_battery_network(initial_charge=4.95).optimize_incumbent(actions)
    remaining = make_battery_network(periods=(59 / 60,), initial_charge=4.95)
    assert remaining.optimize_incumbent(actions) == pytest.approx(-0.05 * 59 / 60)


def test_bounded_correction_fixes_small_soc_mismatch_and_minimizes_change() -> None:
    network = make_battery_network(initial_charge=4.95)
    original = {"battery:discharge": (5.0,), "battery:charge": (0.0,)}
    network.optimize_incumbent(original, correction_power=0.1, correction_energy=0.25)
    actions = network.action_snapshot()
    assert actions["battery:discharge"][0] == pytest.approx(4.95, abs=1e-7)
    assert actions["battery:charge"][0] == pytest.approx(0.0, abs=1e-7)
    assert not network.relaxations
    assert original["battery:discharge"] == (5.0,)


@pytest.mark.parametrize("power,energy,used", [(0.04, 0.25, {}), (0.1, 0.04, {}), (0.1, 0.25, {"battery": 0.21})])
def test_correction_rejects_power_energy_or_lifetime_budget_overrun(power, energy, used) -> None:
    from custom_components.haeo_homusman.core.model.infeasibility import InfeasibleError

    network = make_battery_network(initial_charge=4.95)
    with pytest.raises(InfeasibleError):
        network.optimize_incumbent(
            {"battery:discharge": (5.0,), "battery:charge": (0.0,)},
            correction_power=power, correction_energy=energy, energy_used=used,
        )


def test_economic_opportunity_alone_does_not_nudge_the_retained_plan() -> None:
    network = make_battery_network()
    original = {"battery:discharge": (0.0,), "battery:charge": (0.0,)}
    network.optimize_incumbent(original, correction_power=0.1, correction_energy=0.25)
    assert network.action_snapshot()["battery:discharge"][0] == pytest.approx(0.0, abs=1e-7)


@pytest.mark.parametrize("direction,limits", [("discharge", {"min_charge": 4.95}), ("charge", {"max_charge": 5.05})])
@pytest.mark.parametrize("budget,last_power", [(0.25, 0.0), (0.025, 0.025)])
def test_retention_repairs_soc_targets_before_minimizing_late_corrections(budget, last_power, direction, limits) -> None:
    network = make_battery_network(
        periods=(1.0, 1.0), charge_limit_cost=100.0, **limits,
    )
    other = "charge" if direction == "discharge" else "discharge"
    original = {f"battery:{direction}": (0.05, 0.05), f"battery:{other}": (0.0, 0.0)}
    network.optimize_incumbent(original, correction_power=0.1, correction_energy=budget)
    actions = network.action_snapshot()
    assert actions[f"battery:{direction}"][0] == pytest.approx(0.05, abs=1e-6)
    assert actions[f"battery:{direction}"][1] == pytest.approx(last_power, abs=1e-6)
    assert sum(actions[f"battery:{other}"]) == pytest.approx(0.0, abs=1e-6)
    penalties = network.primary_cost_by_element()["battery", "SoC limits"]
    assert penalties == pytest.approx(last_power * 100, abs=1e-5)
    assert original[f"battery:{direction}"] == (0.05, 0.05)


@pytest.mark.parametrize("initial,direction,limits", [
    (4.9, "charge", {"min_charge": 4.95}), (5.1, "discharge", {"max_charge": 5.05}),
])
def test_soc_recovery_can_override_the_later_correction_preference(initial, direction, limits) -> None:
    network = make_battery_network(
        periods=(1.0, 1.0), initial_charge=initial, charge_limit_cost=100.0, **limits,
    )
    original = {"battery:discharge": (0.0, 0.0), "battery:charge": (0.0, 0.0)}
    network.optimize_incumbent(original, correction_power=0.1, correction_energy=0.25)
    actions = network.action_snapshot()
    assert actions[f"battery:{direction}"][0] == pytest.approx(0.05, abs=1e-6)
    assert actions[f"battery:{direction}"][1] == pytest.approx(0.0, abs=1e-6)


def test_charge_and_discharge_share_the_power_correction_bound() -> None:
    from custom_components.haeo_homusman.core.model.infeasibility import InfeasibleError

    original = {"battery:discharge": (5.06,), "battery:charge": (5.06,)}
    with pytest.raises(InfeasibleError):
        make_battery_network().optimize_incumbent(original, correction_power=0.1, correction_energy=0.25)
    network = make_battery_network()
    network.optimize_incumbent(original, correction_power=0.2, correction_energy=0.25)
    assert network.action_snapshot()["battery:discharge"][0] == pytest.approx(5.0)
    assert network.action_snapshot()["battery:charge"][0] == pytest.approx(5.0)


def test_reference_and_elapsed_budget_survive_repeated_extensions() -> None:
    from custom_components.haeo_homusman.coordinator.plan_acceptance import elapsed_corrections, extend_reference

    original = {"battery:discharge": (1.0, 2.0), "battery:charge": (0.0, 0.0)}
    corrected = {"battery:discharge": (0.9, 2.1), "battery:charge": (0.0, 0.0)}
    used = elapsed_corrections((0., 3600., 7200.), corrected, original, 1800., {})
    assert used["battery"] == pytest.approx(0.05)
    next_actions = {"battery:discharge": (0.9, 2.1, 3.0), "battery:charge": (0.0, 0.0, 0.0)}
    reference = extend_reference((1800., 3600., 7200., 9000.), (0., 3600., 7200.), original, next_actions)
    assert reference["battery:discharge"] == (1.0, 2.0, 3.0)
    total = elapsed_corrections((1800., 3600., 7200., 9000.), next_actions, reference, 7200., used)
    assert total["battery"] == pytest.approx(0.2)


def test_broad_conflict_reports_a_feasible_commitment_adjustment(monkeypatch) -> None:
    from custom_components.haeo_homusman.core.model import network
    from custom_components.haeo_homusman.core.model.infeasibility import InfeasibleError, RowLabel

    monkeypatch.setattr(network, "conflicting_rows", lambda *args, **kwargs: (RowLabel("LP", "row", 0),) * 11)
    with pytest.raises(InfeasibleError) as error:
        make_battery_network().optimize_incumbent({"battery:discharge": (6.0,), "battery:charge": (0.0,)})
    assert len(error.value.conflicts) == 1
    assert error.value.conflicts[0].element == "battery:discharge"
    assert "-1 kW" in error.value.conflicts[0].constraint


def test_confidence_preserves_current_price_and_shrinks_distant_spikes() -> None:
    from custom_components.haeo_homusman.coordinator.plan_acceptance import adjust_tariff, tariff_weights

    values = np.full(48, -0.1)
    values[0] = 3.0
    values[24] = 2.0
    result = adjust_tariff(values, np.arange(49) * 3600, tariff_weights({'forecast_confidence_enabled': True}))
    assert result[0] == 3.0
    assert 0.8 < result[24] < 1.6
    assert result[-1] < 0
    assert values[24] == 2.0


def test_grid_gate_adjustments_preserve_raw_prices_and_reverse_export_sign() -> None:
    from custom_components.haeo_homusman.coordinator.plan_acceptance import grid_tariff_adjustments, tariff_weights
    from custom_components.haeo_homusman.core.schema.elements import ElementType

    prices = np.array([0.1, 0.1, 1.0])
    configs = {"grid": {"element_type": ElementType.GRID, "pricing": {
        "price_source_target": prices, "price_target_source": prices,
    }}}
    adjustments = grid_tariff_adjustments(
        configs, (0.0, 3600.0, 36000.0, 39600.0), tariff_weights({"forecast_confidence_enabled": True})
    )
    assert adjustments["grid:import"][0] == 0.0
    assert adjustments["grid:import"][-1] < 0.0
    np.testing.assert_allclose(adjustments["grid:export"], -adjustments["grid:import"])
    np.testing.assert_allclose(prices, [0.1, 0.1, 1.0])


@pytest.mark.parametrize(
    ("committed", "threshold", "allowed", "expected"),
    [(0.0, 0.02, True, "accepted"), (0.0, 0.06, True, "below_threshold"),
     (5.0, 0.0, True, "below_threshold"), (6.0, 0.02, True, "incumbent_infeasible"),
     (0.0, 0.02, False, "acceptance_interval"), (6.0, 0.02, False, "incumbent_infeasible")],
)
def test_gate_uses_same_horizon_benchmark(monkeypatch, committed, threshold, allowed, expected) -> None:
    from custom_components.haeo_homusman.coordinator import plan_acceptance

    def build_incumbent(name, configs, periods, *, relax_infeasible):
        assert configs == {}
        assert periods == (3600.0,)
        assert not relax_infeasible
        return make_battery_network()

    monkeypatch.setattr(plan_acceptance, "build_network", build_incumbent)
    candidate = make_battery_network()
    cost = candidate.optimize()
    result = plan_acceptance.assess_plan(
        {}, (3600.0,), (3600.0, 7200.0), candidate.action_snapshot(),
        cost, (3600.0, 7200.0), {"battery:discharge": (committed,), "battery:charge": (0.0,)}, threshold,
        candidate, economic_replacement_allowed=allowed,
    )
    assert result.reason == expected
    if expected == "acceptance_interval":
        assert result.continuation is not None
        assert result.benefit == pytest.approx(0.05)
    if expected == "accepted":
        assert result.benefit_drivers == "battery:discharge +0.050"
    if expected == 'incumbent_infeasible':
        assert any('limit' in row.constraint for row in result.conflicts)

def test_spike_scale_controls_deviation_without_time_weighting() -> None:
    from custom_components.haeo_homusman.coordinator.plan_acceptance import adjust_tariff, tariff_weights

    values = np.full(48, 0.25)
    values[0] = 2
    values[24] = 1
    boundaries = np.arange(49) * 3600
    assert adjust_tariff(values, boundaries, tariff_weights({})) is values
    small = adjust_tariff(values, boundaries, tariff_weights({
        "spike_suppression_enabled": True, "spike_scale_cents_per_kwh": 15,
    }))
    large = adjust_tariff(values, boundaries, tariff_weights({
        "spike_suppression_enabled": True, "spike_scale_cents_per_kwh": 150,
    }))
    assert small[0] == large[0] == values[0]
    assert small[24] < large[24] < values[24]

def test_holds_all_overlapping_actions_and_extends_only_the_tail(monkeypatch) -> None:
    from custom_components.haeo_homusman.coordinator import plan_acceptance

    monkeypatch.setattr(plan_acceptance, "build_network", lambda *args, **kwargs: make_battery_network((1., 1., 1.)))
    candidate = make_battery_network((1., 1., 1.))
    cost = candidate.optimize()
    result = plan_acceptance.assess_plan(
        {}, (3600., 3600., 3600.), (0., 3600., 7200., 10800.),
        candidate.action_snapshot(), cost, (0., 3600., 7200.),
        {"battery:discharge": (1., 2.), "battery:charge": (0., 0.)}, 1.,
    )
    assert result.reason == "below_threshold"
    assert result.continuation is not None
    assert result.continuation.action_snapshot()["battery:discharge"] == pytest.approx((1., 2., 2.))


def test_future_commitment_can_make_the_incumbent_infeasible(monkeypatch) -> None:
    from custom_components.haeo_homusman.coordinator import plan_acceptance

    monkeypatch.setattr(plan_acceptance, "build_network", lambda *args, **kwargs: make_battery_network((1., 1.)))
    candidate = make_battery_network((1., 1.))
    cost = candidate.optimize()
    result = plan_acceptance.assess_plan(
        {}, (3600., 3600.), (0., 3600., 7200.),
        candidate.action_snapshot(), cost, (0., 3600., 7200.),
        {"battery:discharge": (4., 4.), "battery:charge": (0., 0.)}, 100.,
    )
    assert result.reason == "incumbent_infeasible"
    assert result.continuation is None
    assert any(row.period == 1 and "held power" in row.constraint for row in result.conflicts)


def test_refinement_preserves_switch_time_and_splits_forecast_values() -> None:
    from custom_components.haeo_homusman.coordinator.plan_acceptance import refine_configs, rolling_boundaries

    original = (1800., 5400., 9000.)
    refined = rolling_boundaries(original, (0., 3600., 7200.), {"battery:discharge": (1., 2.)})
    assert refined == (1800., 3600., 5400., 7200., 9000.)
    result = refine_configs({"element": {"price": np.array([0.2, 0.4])}}, original, refined)
    assert result["element"]["price"] == pytest.approx([0.2, 0.2, 0.4, 0.4])


def make_grid_tracking_network(load=1.0, **kwargs):
    """Build a battery and fixed household load behind an external grid meter."""
    network = make_battery_network(connected=True, **kwargs)
    for name, source, sink in (("utility", True, True), ("load", False, True)):
        network.add({"element_type": MODEL_ELEMENT_TYPE_NODE, "name": name,
                     "is_source": source, "is_sink": sink})
    for name, source, target, price in (
        ("utility:import", "utility", "grid", 0.4),
        ("utility:export", "grid", "utility", -0.1),
    ):
        network.add({"element_type": MODEL_ELEMENT_TYPE_CONNECTION, "name": name,
                     "source": source, "target": target, "tags": {1}, "is_external": True,
                     "segments": {"pricing": {"segment_type": "pricing", "price": price}}})
    network.add({"element_type": MODEL_ELEMENT_TYPE_CONNECTION, "name": "load:connection",
                 "source": "grid", "target": "load", "tags": {1},
                 "segments": {"power_limit": {"segment_type": "power_limit", "max_power": load, "fixed": True}}})
    return network


@pytest.mark.parametrize("target", [-0.3, 0.0, 0.3])
@pytest.mark.parametrize("load", [0.95, 1.05])
def test_retained_grid_target_precedes_minimum_battery_change(target, load) -> None:
    network = make_grid_tracking_network(load=load)
    reference = {"battery:discharge": (1.0 - target,), "battery:charge": (0.0,),
                 "utility:grid_net": (target,)}
    network.optimize_incumbent(reference, correction_power=0.1, correction_energy=0.25)
    actions = network.action_snapshot()
    assert actions["utility:grid_net"] == pytest.approx((target,), abs=1e-6)
    assert actions["battery:discharge"] == pytest.approx((load - target,), abs=1e-6)


@pytest.mark.parametrize("power,energy,used,expected", [
    (0.02, 0.25, {}, 0.03), (0.1, 0.02, {}, 0.03),
    (0.1, 0.25, {"battery": 0.24}, 0.04), (0.0, 0.0, {}, 0.05),
])
def test_unreachable_grid_target_respects_adjustment_budgets(power, energy, used, expected) -> None:
    network = make_grid_tracking_network(load=1.05)
    network.optimize_incumbent(
        {"battery:discharge": (1.0,), "battery:charge": (0.0,), "utility:grid_net": (0.0,)},
        correction_power=power, correction_energy=energy, energy_used=used,
    )
    assert network.action_snapshot()["utility:grid_net"] == pytest.approx((expected,), abs=1e-6)


def test_soc_protection_precedes_grid_tracking() -> None:
    network = make_grid_tracking_network(load=1.05, initial_charge=1.0, min_charge=0.05, charge_limit_cost=100.0)
    network.optimize_incumbent(
        {"battery:discharge": (1.0,), "battery:charge": (0.0,), "utility:grid_net": (0.0,)},
        correction_power=0.1, correction_energy=0.25,
    )
    assert network.action_snapshot()["battery:discharge"] == pytest.approx((0.95,), abs=1e-6)
    assert network.action_snapshot()["utility:grid_net"] == pytest.approx((0.1,), abs=1e-6)


def test_grid_tracking_does_not_constrain_new_tail() -> None:
    network = make_grid_tracking_network(load=np.array([1.05, 1.0]), periods=(1.0, 1.0))
    network.optimize_incumbent(
        {"battery:discharge": (1.0,), "battery:charge": (0.0,), "utility:grid_net": (0.0,)},
        correction_power=0.1, correction_energy=0.25,
    )
    actions = network.action_snapshot()
    assert actions["utility:grid_net"][0] == pytest.approx(0.0, abs=1e-6)
    assert actions["battery:discharge"][1] > 1.0


def test_grid_reference_survives_extensions_without_spending_battery_budget() -> None:
    from custom_components.haeo_homusman.coordinator.plan_acceptance import (
        correction_summary, elapsed_corrections, extend_reference,
    )

    original = {"battery:discharge": (1.0,), "battery:charge": (0.0,), "utility:grid_net": (0.0,)}
    actions = {"battery:discharge": (1.05, 2.0), "battery:charge": (0.0, 0.0), "utility:grid_net": (0.02, -1.0)}
    reference = extend_reference((1800., 3600., 7200.), (0., 3600.), original, actions)
    assert reference["utility:grid_net"] == (0.0, -1.0)
    assert reference["battery:discharge"] == (1.0, 2.0)
    used = elapsed_corrections((1800., 3600., 7200.), actions, reference, 3600., {})
    assert used == pytest.approx({"battery": 0.025})
    summary = correction_summary((1800., 3600., 7200.), actions, reference, {})
    assert set(summary) == {"battery"}
    assert summary["battery"]["energy_kwh"] == pytest.approx(0.025)


@pytest.mark.parametrize(("late", "accepted"), [(False, True), (True, False)])
def test_direct_discount_changes_only_gate_not_candidate_or_retained_solve(
    monkeypatch: pytest.MonkeyPatch, late: bool, accepted: bool,
) -> None:
    """Reject a remote improvement without changing either optimisation."""

    periods = (0.5, 11.5, 0.5)
    candidate = make_battery_network(periods=periods)
    incumbent = make_battery_network(periods=periods)
    prices = np.array([0.0, 0.0, -0.1] if late else [-0.1, 0.0, 0.0])
    for network in (candidate, incumbent):
        network.elements["battery:discharge"]._segments["pricing"].price = prices.copy()
    cost = candidate.optimize()
    actions = candidate.action_snapshot()
    monkeypatch.setattr(plan_acceptance, "build_network", lambda *_args, **_kwargs: incumbent)
    boundaries = (0.0, 1800.0, 43200.0, 45000.0)
    result = plan_acceptance.assess_plan(
        {}, tuple(p * 3600 for p in periods), boundaries, actions, cost, boundaries,
        dict.fromkeys(actions, (0.0, 0.0, 0.0)), 0.1, candidate,
        discount=plan_acceptance.BenefitDiscount(1.0, 6.0, 0.0),
    )
    assert cost == pytest.approx(-0.25)
    assert (result.continuation is None) is accepted
    assert result.incumbent_cost == pytest.approx(0.0)
    assert result.benefit_before_time_discount == pytest.approx(0.25)
    assert result.benefit == pytest.approx(0.25 if not late else 0.0682, abs=0.001)
    assert candidate.action_snapshot() == actions
    np.testing.assert_array_equal(candidate.elements["battery:discharge"]._segments["pricing"].price, prices)


def test_discount_integrates_variable_intervals_and_preserves_signed_costs() -> None:
    """Keep interval splitting invariant while retaining constraint penalties."""

    discount = BenefitDiscount(1.0, 6.0, 0.1)
    coarse = discount.intervals((0.0, 13 * 3600.0))[0]
    boundaries = (0.0, 1800.0, 3600.0, 7 * 3600.0, 13 * 3600.0)
    fine = discount.intervals(boundaries)
    assert np.dot(fine, np.diff(boundaries)) / boundaries[-1] == pytest.approx(coarse)
    assert fine[0] == pytest.approx(1.0)
    assert fine[1] == pytest.approx(1.0)
    assert discount.at(7) == pytest.approx(0.55)
    assert discount.at(13) == pytest.approx(0.325)
    assert BenefitDiscount(0.0, 1.0, 1.0).intervals(boundaries) == pytest.approx(np.ones(4))
    assert benefit_discount({}) is None
    assert benefit_discount({"benefit_time_discount_enabled": True}) == BenefitDiscount(1.0, 6.0, 0.0)
    network = make_battery_network(periods=(1.0, 1.0))
    network.optimize()
    before = network.action_snapshot()
    raw = network.primary_cost_by_element()
    weighted = network.primary_cost_by_element(period_weights=np.array([1.0, 0.25]))
    # Discount economic cycle charges/revenue, never the battery constraint penalty.
    assert weighted["battery", "SoC limits"] == raw["battery", "SoC limits"]
    assert weighted["battery:discharge", ""] == pytest.approx(-0.05)
    assert network.action_snapshot() == before


def test_direct_discount_does_not_discount_soc_penalty_or_bypass_infeasibility(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep physical feasibility independent of economic weighting."""

    candidate = make_battery_network(initial_charge=0.1, min_charge=0.1, charge_limit_cost=10.0)
    candidate.optimize()
    raw = candidate.primary_cost_by_element()
    discounted = candidate.primary_cost_by_element(period_weights=np.zeros(1), terminal_weight=0.0)
    assert discounted["battery", "SoC limits"] == raw["battery", "SoC limits"]
    incumbent = make_battery_network()
    monkeypatch.setattr(plan_acceptance, "build_network", lambda *_args, **_kwargs: incumbent)
    result = plan_acceptance.assess_plan(
        {}, (3600.0,), (0.0, 3600.0), candidate.action_snapshot(), 0.0,
        (0.0, 3600.0), {"battery:discharge": (99.0,), "battery:charge": (0.0,)}, 100,
        candidate, discount=plan_acceptance.BenefitDiscount(0.0, 0.1, 0.0),
    )
    assert result.reason == "incumbent_infeasible"
    assert result.continuation is None


def test_direct_discount_applies_after_tariff_adjustment_and_to_policy_and_tag_prices() -> None:
    """Apply a single time weight to every timed economic term."""
    network = make_battery_network(periods=(1.0, 1.0))
    network.elements["battery:discharge"]._segments["pricing"]._tag_prices = {1: np.array([0.01, 0.01])}
    network.elements["battery:discharge"]._segments["pricing"].price = np.array([-0.01, -0.1])
    network.optimize()
    weights = np.array([1.0, 0.25])
    tariff_delta = {"battery:discharge": np.array([0.0, 0.02])}
    raw = network.primary_cost_by_element(tariff_delta)
    weighted = network.primary_cost_by_element(tariff_delta, period_weights=weights)
    assert weighted["battery:discharge", ""] == pytest.approx(raw["battery:discharge", ""] * 0.25)
    policy = PolicyPricing(name="rule", periods=network.periods, solver=network._solver,
        price=np.array([0.1, 0.2]), priced_flows=[(network.elements["battery:discharge"], 1)])
    network.elements["rule"] = policy
    costs = network.primary_cost_by_element(period_weights=weights)
    assert costs["rule", ""] == pytest.approx(0.25)


def test_direct_discount_terminal_energy_uses_horizon_end_weight() -> None:
    """Prevent distant terminal energy from bypassing the gate discount."""
    network = make_battery_network(periods=(24.0,), capacity=5.0, salvage_value=0.07)
    network.optimize()
    snapshot = network.action_snapshot()
    discount = BenefitDiscount(0.0, 6.0, 0.0)
    costs = network.primary_cost_by_element(
        terminal_weight=discount.at(24), period_weights=discount.intervals((0.0, 86400.0)),
    )
    assert costs["battery", "terminal energy"] == pytest.approx(-0.35 / 16)
    assert network.action_snapshot() == snapshot


def test_ev_minimum_deadline_and_optional_car_ceiling_compose() -> None:
    """An EV can exceed its required departure minimum without exceeding its car ceiling."""
    from custom_components.haeo_homusman.core.adapters.elements.ev import adapter
    from custom_components.haeo_homusman.core.schema import as_connection_target
    from custom_components.haeo_homusman.core.schema.elements import ElementType
    config = {
        "element_type": ElementType.EV, "name": "car", "connection": as_connection_target("home"),
        "vehicle": {"capacity": np.full(3, 10.0), "energy_per_distance": 0.2, "current_soc": 0.1,
                    "min_charge_percentage": np.array([0.1, 0.1, 0.5]),
                    "max_charge_percentage": np.full(3, 0.8)},
        "charging": {"max_charge_rate": np.array([0.0, 10.0]), "connected": True},
        "public_charging": {"public_charging_price": 0.6}, "efficiency": {},
        "advanced": {"charge_limit_cost": 100.0},
    }
    elements = adapter.model_elements(config)
    np.testing.assert_allclose(elements[0]["max_charge"], [8, 8, 8])
    network = Network(name="family_ev", periods=np.ones(2))
    network.add({"element_type": MODEL_ELEMENT_TYPE_NODE, "name": "home", "is_source": True, "is_sink": True})
    for element in elements:
        if element["element_type"] == MODEL_ELEMENT_TYPE_CONNECTION:
            element["tags"] = {1}
        network.add(element)
    network.optimize()
    values = network.elements["car"].stored_energy.value(network._solver.column_values())
    assert values[-1] == pytest.approx(8)
    assert values[-1] >= 5
    config["vehicle"].pop("max_charge_percentage")
    assert "max_charge" not in adapter.model_elements(config)[0]
