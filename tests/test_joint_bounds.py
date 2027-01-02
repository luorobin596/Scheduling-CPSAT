"""Check bound certificates independently of any particular clinic month."""

from itertools import combinations_with_replacement, pairwise, product
from random import Random

import pytest

from scheduling.backfill import apply_month_backfill
from scheduling.bounds import leximin_upper_bound, normal_lower_bound
from scheduling.domain import Metrics
from scheduling.scoring import score
from scheduling.solver import optimize_normal_month
from tests.staffing_matrix_helpers import base_ortho_config, verify_feasible_result


def test_bounds_on_random_integer_metrics():
    rng = Random(591)
    for _ in range(1200):
        n, weeks = rng.randint(1, 8), rng.randint(1, 6)

        def row(n=n):
            return tuple(rng.randint(0, 5) for _ in range(n))

        def matrix(weeks=weeks):
            return tuple(row() for _ in range(weeks))

        weekly = matrix()
        capacities = row()
        m = Metrics(
            singles=tuple(map(sum, zip(*weekly))),
            weekly_singles=weekly,
            capacities=capacities,
            hours=tuple(rng.randint(0, c) for c in capacities),
            late=matrix(),
            ac=matrix(),
            early=matrix(),
            bc=matrix(),
            ab=matrix(),
            late_targets=matrix(),
            ac_targets=matrix(),
            early_targets=matrix(),
            other_patterns=tuple(matrix() for _ in range(rng.randrange(5))),
        )
        scores = score(m)
        for i, value in enumerate(scores):
            assert normal_lower_bound(scores[:i], m) <= value
        priority_scores = score(m, ac_priority=True)
        for i, value in enumerate(priority_scores):
            assert normal_lower_bound(priority_scores[:i], m, ac_priority=True) <= value


def test_same_ac_width_does_not_prove_same_dispersion():
    from scheduling.bounds import _dispersion

    for n in range(2, 7):
        for row in product(range(4), repeat=n):
            actual = n * sum(x * x for x in row) - sum(row) ** 2
            assert _dispersion(max(row) - min(row), n) <= actual
    # Width one: 0,0,0,0,1 reaches four. 0,0,0,1,1 gives six.
    assert _dispersion(1, 5) == 4


def test_leximin_ceiling_for_every_sorted_prefix():
    for n in range(2, 7):
        for values in combinations_with_replacement(range(0, 1921, 240), n):
            rank = (sum(values), *values[:-1], 0)
            for i in range(1, n):
                assert rank[i] <= leximin_upper_bound(rank, i, (240, 480))
    assert leximin_upper_bound((2400, 480, 480, 0), 1, (240,)) == 720
    assert leximin_upper_bound((2400, 0, 1200, 0), 2, (240,)) == 1200


@pytest.mark.parametrize("ac_priority", [False, True])
def test_joint_matches_full_search(monkeypatch, ac_priority):
    cfg = base_ortho_config(month="2026-02", staff_count=2, leave_days=0)
    cfg["shifts"] = cfg["shifts"][:2]
    weekly = [
        {"weekday": w, "shiftIds": [s["shiftId"] for s in cfg["shifts"]]}
        for w in (1, 6)
    ]
    cfg["calendar"]["weeklyOpen"] = cfg["roles"][0]["weeklyOpen"] = weekly
    for staff in cfg["staff"]:
        staff["availableWeekly"] = weekly
    cfg["coverage"]["dailyDistinctMinimums"] = []
    cfg["coverage"]["slots"] = [
        dict(s, targetCount=2, maximumCount=2)
        for s in cfg["coverage"]["slots"]
        if s["weekday"] in (1, 6) and s["shiftId"] in weekly[0]["shiftIds"]
    ]
    cfg["comfortPolicy"].update(
        applicableWeekdays=[1],
        acTarget=0,
        otherLateTarget=0,
        earlyTarget=1,
        patternMapping={
            "late": [],
            "early": [weekly[0]["shiftIds"]],
            "combination": [],
            "other": [],
        },
    )

    def solve():
        result = optimize_normal_month(
            cfg, joint=True, ac_priority=ac_priority, total_budget_seconds=60
        )
        from scheduling.snapshots import (
            deserialize_normal_snapshot,
            serialize_normal_snapshot,
        )

        final = apply_month_backfill(result, seed=0)
        verify_feasible_result(final, "tiny")
        payload = serialize_normal_snapshot(result.month_input, final.normal_snapshot)
        assert deserialize_normal_snapshot(payload) == final.normal_snapshot
        assert (
            result.proven_prefix == (17 if ac_priority else 19)
            and result.extra_info["status"] == "OPTIMAL"
        )
        return result

    fast = solve()
    if ac_priority:
        info = fast.extra_info
        assert [row["name"] for row in info["layers"]] == [
            "leximin_1", "leximin_2", "doubles"
        ]
        assert sum(info["selectedValues"][:-1]) == info["selectedTotalMinutes"]
    assert any(layer.by_bound for layer in fast.layers)
    assert any(layer.get("byBound") for layer in fast.extra_info["layers"])
    monkeypatch.setattr(
        "scheduling.solver.normal_lower_bound", lambda *args, **kwargs: None
    )
    monkeypatch.setattr("scheduling.joint.leximin_upper_bound", lambda *args: 999999)
    slow = solve()
    assert fast.score == slow.score
    assert fast.saturday_pair_count == slow.saturday_pair_count
    assert fast.extra_info["selectedValues"] == slow.extra_info["selectedValues"]


def test_ac_priority_order_and_oracle():
    from dataclasses import replace

    from scheduling.solver import solve_candidates
    from tests.test_solver_oracle import blank_metrics

    ones = (1,) * 5
    base = replace(blank_metrics(ones), ac_targets=(ones, ones))

    def candidate(*row):
        return replace(base, ac=(row, ones))

    ordered = [
        candidate(*ones),
        candidate(0, 1, 1, 1, 1),
        candidate(2, 1, 1, 1, 1),
        candidate(0, 0, 1, 1, 1),
        candidate(0, 2, 1, 1, 1),
        candidate(2, 2, 1, 1, 1),
        candidate(3, 1, 1, 1, 1),
    ]
    for better, worse in pairwise(ordered):
        result = solve_candidates([worse, better], ac_priority=True)
        assert result["proven_prefix"] == 17
        assert result["selected"] == 1
        assert result["score"] == score(better, ac_priority=True)
    assert score(ordered[1]) == score(ordered[2])
    assert score(ordered[1], ac_priority=True)[8:11] == (1, 0, 1)
    assert score(ordered[2], ac_priority=True)[8:11] == (1, 1, 1)


@pytest.mark.parametrize(
    "version, count", [("comfort-cpsat-v2", 19), ("comfort-cpsat-v3", 17)]
)
def test_worker_ac_version(version, count):
    from queue import SimpleQueue

    from scheduling.rest import build_month_input
    from scheduling.snapshots import (
        deserialize_final_snapshot,
        deserialize_normal_snapshot,
        reconstruct_month_input,
        verify_final_snapshot,
    )
    from scheduling.worker import solve_run_worker

    cfg = base_ortho_config(staff_count=4)
    snapshot = {
        "configuration": cfg,
        "modelVersion": version,
        "effectivePolicy": build_month_input(cfg).policy,
    }
    q = SimpleQueue()
    solve_run_worker({"inputSnapshot": snapshot, "seed": 0, "budgetMs": 3000}, q)
    while not q.empty():
        event = q.get()
    assert event["type"] == "final_result", event
    payload = event["normalPayload"]
    assert len(payload["objectives"]) == count
    mi = reconstruct_month_input(snapshot, payload)
    normal = deserialize_normal_snapshot(payload)
    final = deserialize_final_snapshot(event["finalPayload"])
    assert not verify_final_snapshot(mi, normal, final)


def test_fairness_before_total_and_doubles():
    from scheduling.joint import _extra_goals

    def rank(hours, doubles, v3=True):
        return tuple(
            value for _, value in _extra_goals(
                sorted(hours), doubles, fairness_first=v3
            )
        )

    assert rank([12, 12, 12], 3) > rank([24, 8, 8], 5)
    assert rank([12, 12, 12], 3, False) < rank([24, 8, 8], 5, False)
    assert rank([0, 12, 12], 2) > rank([0, 8, 24], 4)
    assert rank([0, 12, 16], 2) > rank([0, 12, 12], 3)
    assert rank([12, 16, 0], 3) > rank([0, 12, 16], 2)


def test_fairness_can_trade_total_for_a_higher_minimum():
    from ortools.sat.python import cp_model

    from scheduling.joint import _extra_goals

    model = cp_model.CpModel()
    balanced = model.new_bool_var("balanced")
    amounts = [8 + 4 * balanced, 8 + 4 * balanced, 24 - 12 * balanced]
    solver = cp_model.CpSolver()
    for _, goal in _extra_goals(amounts, 5 - 2 * balanced, fairness_first=True):
        model.maximize(goal)
        assert solver.solve(model) == cp_model.OPTIMAL
        model.add(goal == solver.value(goal))
    assert [solver.value(x) for x in amounts] == [12, 12, 12]
