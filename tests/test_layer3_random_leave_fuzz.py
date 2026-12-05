"""Layer 3 verification: random-leave fuzz testing across 3 clinic archetypes (CPF-REQ-031-L3).

Prerequisites:
  - 2026-12-02-optimize-ratio-dispersion-convergence (CPF-REQ-029)
  - 2026-12-02-add-actionable-infeasibility-diagnostics (CPF-REQ-030)
  - 2026-12-02-verify-pairwise-clinic-matrix (CPF-REQ-031-L2)

Fixed weekly targets: 1 AC / 2 other late / 2 early (Mon-Fri).
Outputs: openspec/changes/2026-12-02-verify-random-leave-fuzz/layer3-report.json
"""

from __future__ import annotations

from datetime import date
import json
import os
from pathlib import Path
import random
import time
from typing import Any

import pytest

from scheduling.backfill import solve_full_month
from scheduling.scoring import score as independent_score
from scheduling.validation import violations
from tests.test_backend_scenario_matrix import (
    SHIFT_A,
    SHIFT_B,
    SHIFT_C,
    _add_peds_role_and_fixed,
    _base_ortho_config,
    _compute_shortfall,
    _month_open_dates,
    _sum_gap,
)

BUDGET_SECONDS = float(os.environ.get("LAYER3_BUDGET_SECONDS", "10.0"))
SAMPLES_PER_ARCHETYPE = int(os.environ.get("FUZZ_SAMPLES_PER_ARCHETYPE", "15"))
REPORT_PATH = (
    Path(__file__).resolve().parent.parent
    / "openspec"
    / "changes"
    / "archive"
    / "2026-12-02-verify-random-leave-fuzz"
    / "layer3-report.json"
)


def _generate_fuzz_cases() -> list[tuple[str, str, int, int, int]]:
    cases: list[tuple[str, str, int, int, int]] = []
    # 15 SMALL (N=3, 4 staff)
    for k in range(SAMPLES_PER_ARCHETYPE):
        cases.append((f"L3-S{k + 1:02d}", "SMALL", 3, 4, 3000 + k))
    # 15 MEDIUM_CLINIC (N=3, 5 staff, ortho + peds 4 fixed)
    for k in range(SAMPLES_PER_ARCHETYPE):
        cases.append((f"L3-M{k + 1:02d}", "MEDIUM_CLINIC", 3, 5, 4000 + k))
    # 15 LARGE (8x N=4/6 staff + 7x N=5/8 staff)
    half = (SAMPLES_PER_ARCHETYPE + 1) // 2
    for k in range(SAMPLES_PER_ARCHETYPE):
        n, staff = (4, 6) if k < half else (5, 8)
        cases.append((f"L3-L{k + 1:02d}", "LARGE", n, staff, 5000 + k))
    return cases


FUZZ_CASES = _generate_fuzz_cases()


def _build_fuzz_config(archetype: str, n: int, staff_count: int, leave_seed: int) -> dict[str, Any]:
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
    if archetype == "MEDIUM_CLINIC":
        _add_peds_role_and_fixed(cfg, qualified_indices=(1, 2), allow_substitution=True)

    open_dates = _month_open_dates("2026-12", {0})
    rnd = random.Random(leave_seed)
    reqs: list[dict[str, Any]] = []
    for i in range(staff_count):
        if rnd.random() < 0.10:
            reqs.append({"staffId": cfg["staff"][i]["staffId"], "submissionState": "NOT_SUBMITTED", "days": []})
            continue
        num_days = rnd.randint(0, 7)
        chosen = sorted(rnd.sample(open_dates, num_days)) if num_days > 0 else []
        days = []
        for ds in chosen:
            wd = date.fromisoformat(ds).weekday()  # 0=Mon..5=Sat
            if rnd.random() < 0.60:
                days.append({"date": ds, "kind": "FULL_OFF", "offShiftIds": []})
            else:
                shift_pool = [SHIFT_A, SHIFT_B] if wd == 5 else [SHIFT_A, SHIFT_B, SHIFT_C]
                days.append({"date": ds, "kind": "PARTIAL_OFF", "offShiftIds": [rnd.choice(shift_pool)]})
        reqs.append({"staffId": cfg["staff"][i]["staffId"], "submissionState": "SUBMITTED", "days": days})

    cfg["requests"] = reqs
    return cfg


@pytest.fixture(scope="module")
def l3_records():
    records: list[dict[str, Any]] = []
    yield records
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


@pytest.mark.parametrize(
    ("case_id", "archetype", "n", "staff_count", "leave_seed"),
    FUZZ_CASES,
    ids=[c[0] for c in FUZZ_CASES],
)
def test_layer3_random_leave_fuzz_case(l3_records, case_id, archetype, n, staff_count, leave_seed):
    cfg = _build_fuzz_config(archetype, n, staff_count, leave_seed)
    t0 = time.monotonic()
    res = solve_full_month(cfg, seed=0, total_budget_seconds=BUDGET_SECONDS)
    elapsed = round(time.monotonic() - t0, 2)

    rec: dict[str, Any] = {
        "case_id": case_id,
        "archetype": archetype,
        "n": n,
        "staff": staff_count,
        "leave_seed": leave_seed,
        "budget_s": BUDGET_SECONDS,
        "status": res.status,
        "elapsed_s": elapsed,
        "proven_prefix": 0,
        "independent_violations": 0,
        "normal_shortfall": None,
        "final_shortfall": None,
        "total_target": None,
        "backfill_count": 0,
        "late_gap": None,
        "ac_gap": None,
        "early_gap": None,
        "singles_r": None,
        "ratio_r_pct": None,
        "diagnostics": sorted({d.code for d in res.diagnostics}),
    }

    if res.status in ("OPTIMAL", "FEASIBLE"):
        assert res.normal_snapshot is not None and res.final_snapshot is not None
        assert res.validation_errors == ()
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
        rec["independent_violations"] = len(ind_viols)
        assert ind_viols == [], f"{case_id} independent violations: {ind_viols[:5]}"
        assert independent_score(ns.metrics) == ns.score, f"{case_id} score mismatch"
        norm_s, tot = _compute_shortfall(res.month_input.config, res.month_input.days, ns.actual_assignments, ns.role_closures)
        fin_s, _ = _compute_shortfall(res.month_input.config, res.month_input.days, fs.assignments, ns.role_closures)
        assert fin_s <= norm_s
        rec.update(
            {
                "proven_prefix": ns.proven_prefix,
                "normal_shortfall": norm_s,
                "final_shortfall": fin_s,
                "total_target": tot,
                "backfill_count": len(fs.backfill_assignments),
                "late_gap": _sum_gap(ns.metrics.late, ns.metrics.late_targets),
                "ac_gap": _sum_gap(ns.metrics.ac, ns.metrics.ac_targets),
                "early_gap": _sum_gap(ns.metrics.early, ns.metrics.early_targets),
                "singles_r": int(ns.score[0]),
                "ratio_r_pct": round(float(ns.score[2]) * 100.0, 2),
            }
        )
    else:
        assert res.normal_snapshot is None and res.final_snapshot is None
        assert res.diagnostics, f"{case_id} infeasible without diagnostics"

    l3_records.append(rec)
