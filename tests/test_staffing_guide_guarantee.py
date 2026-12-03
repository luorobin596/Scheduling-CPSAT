"""Automated guarantee verification for the staffing guide table (CPF-REQ-032).

Reads the single source of truth `web/src/staffingGuideData.json` directly so the
UI table and backend solver verification can never drift out of sync.

For every (N, P) pair listed in the table, verifies three boundary/realistic scenarios
under the documented standard clinic assumptions:
  1. zero_leave:     0 personal leave days (verifies P never exceeds Saturday cap 2N-1)
  2. critical_leave: P-2 staff take full leave on the same weekday (verifies exact safe-leave boundary)
  3. mixed_leave:    3 random leave days/staff mixing FULL_OFF and PARTIAL_OFF respecting same-day <= P-2

Plus 2 negative tightness tests verifying that P = 2N (exceeding guaranteedMaxStaff = 2N-1)
with 0 leave triggers DAILY_CAPACITY_EXCEEDED_BY_STAFF.

Run (fast CI mode, ~30-60s):
  uv run pytest tests/test_staffing_guide_guarantee.py -v

Run (full 60s quality mode):
  GUIDE_FULL_QUALITY=1 GUIDE_BUDGET_SECONDS=60 uv run pytest tests/test_staffing_guide_guarantee.py -v
"""

from __future__ import annotations

from datetime import date
import json
import os
from pathlib import Path
import random

import pytest

from scheduling.backfill import solve_full_month
from scheduling.scoring import score as independent_score
from scheduling.validation import violations
from tests.test_backend_scenario_matrix import (
    SHIFT_A,
    SHIFT_B,
    SHIFT_C,
    _base_ortho_config,
    _compute_shortfall,
    _month_open_dates,
)

GUIDE_PATH = Path(__file__).resolve().parent.parent / "web" / "src" / "staffingGuideData.json"
GUIDE_DATA = json.loads(GUIDE_PATH.read_text(encoding="utf-8"))

FULL_QUALITY = os.environ.get("GUIDE_FULL_QUALITY", "0") == "1"
BUDGET_SECONDS = float(os.environ.get("GUIDE_BUDGET_SECONDS", "60.0" if FULL_QUALITY else "15.0"))
STOP_AFTER_LAYER = None if FULL_QUALITY else 4


def _all_guide_pairs() -> list[tuple[int, int]]:
    pairs: list[tuple[int, int]] = []
    for row in GUIDE_DATA["rows"]:
        n = int(row["demandPerShift"])
        assert row["saturdayTotalSlots"] == 2 * n - 1
        assert row["guaranteedMaxStaff"] == 2 * n - 1
        for p in row["recommendedStaff"]:
            assert p <= row["guaranteedMaxStaff"], f"Recommended P={p} exceeds guaranteedMaxStaff for N={n}"
            pairs.append((n, int(p)))
    return pairs


GUIDE_PAIRS = _all_guide_pairs()


def _build_scenario_config(n: int, staff_count: int, scenario: str) -> dict:
    cfg = _base_ortho_config(
        month="2026-12",
        n=n,
        staff_count=staff_count,
        leave_days=0,
        applicable_weekdays=[1, 2, 3, 4, 5],
        ac_target=1,
        other_late_target=2,
        early_target=2,
    )
    open_dates = _month_open_dates("2026-12", {0})
    max_same_day_full_off = max(0, staff_count - 2)

    if scenario == "zero_leave":
        return cfg

    if scenario == "critical_leave":
        # Exactly P-2 staff take FULL_OFF on the same weekday (2026-12-08 Tue), leaving exactly 2 staff.
        for i in range(max_same_day_full_off):
            cfg["requests"][i]["days"] = [{"date": "2026-12-08", "kind": "FULL_OFF", "offShiftIds": []}]
        return cfg

    if scenario == "mixed_leave":
        rnd = random.Random(7000 + n * 100 + staff_count)
        full_off_count_by_date: dict[str, int] = {}
        for i in range(staff_count):
            days = []
            # 2 FULL_OFF (strictly respecting same-day <= P-2) + 1 PARTIAL_OFF
            full_pool = [d for d in open_dates if full_off_count_by_date.get(d, 0) < max_same_day_full_off]
            chosen_full = sorted(rnd.sample(full_pool, min(2, len(full_pool))))
            for ds in chosen_full:
                full_off_count_by_date[ds] = full_off_count_by_date.get(ds, 0) + 1
                days.append({"date": ds, "kind": "FULL_OFF", "offShiftIds": []})
            partial_pool = [d for d in open_dates if d not in chosen_full]
            ds_p = rnd.choice(partial_pool)
            wd = date.fromisoformat(ds_p).weekday()
            shift_pool = [SHIFT_A, SHIFT_B] if wd == 5 else [SHIFT_A, SHIFT_B, SHIFT_C]
            days.append({"date": ds_p, "kind": "PARTIAL_OFF", "offShiftIds": [rnd.choice(shift_pool)]})
            days.sort(key=lambda x: x["date"])
            cfg["requests"][i]["days"] = days
        return cfg

    raise ValueError(f"Unknown scenario: {scenario}")


@pytest.mark.parametrize(("n", "staff_count"), GUIDE_PAIRS, ids=[f"N{n}-P{p}" for n, p in GUIDE_PAIRS])
@pytest.mark.parametrize("scenario", ["zero_leave", "critical_leave", "mixed_leave"])
def test_staffing_guide_pair_is_guaranteed_schedulable(n: int, staff_count: int, scenario: str):
    cfg = _build_scenario_config(n, staff_count, scenario)
    res = solve_full_month(
        cfg,
        seed=0,
        total_budget_seconds=BUDGET_SECONDS,
        stop_after_layer=STOP_AFTER_LAYER,
    )
    assert res.status in ("OPTIMAL", "FEASIBLE"), (
        f"Guide pair (N={n}, P={staff_count}) failed under {scenario}: status={res.status} diag={res.diagnostics}"
    )
    assert res.validation_errors == ()
    assert res.normal_snapshot is not None and res.final_snapshot is not None

    ns, fs = res.normal_snapshot, res.final_snapshot
    rests_map = {sid: plan.rest_dates for sid, plan in res.month_input.rest_plans.items()}
    ind_viols = violations(
        res.month_input.config,
        res.month_input.days,
        rests_map,
        ns.actual_assignments,
        virtual_assignments=ns.virtual_assignments,
        max_shifts=res.month_input.policy["dailyRules"]["maxShifts"],
    )
    assert ind_viols == [], f"Independent violations for (N={n}, P={staff_count}, {scenario}): {ind_viols[:5]}"
    assert independent_score(ns.metrics) == ns.score

    norm_s, _ = _compute_shortfall(res.month_input.config, res.month_input.days, ns.actual_assignments, ns.role_closures)
    fin_s, _ = _compute_shortfall(res.month_input.config, res.month_input.days, fs.assignments, ns.role_closures)
    assert fin_s <= norm_s


@pytest.mark.parametrize(("n", "over_staff"), [(2, 4), (3, 6)], ids=["N2-P4-over", "N3-P6-over"])
def test_exceeding_guaranteed_max_staff_triggers_capacity_diagnostic(n: int, over_staff: int):
    cfg = _base_ortho_config(month="2026-12", n=n, staff_count=over_staff, leave_days=0)
    res = solve_full_month(cfg, seed=0, total_budget_seconds=10.0)
    assert res.status in ("INFEASIBLE", "NO_SOLUTION_FOUND")
    assert res.normal_snapshot is None
    assert any(d.code == "DAILY_CAPACITY_EXCEEDED_BY_STAFF" and d.date is not None for d in res.diagnostics)
