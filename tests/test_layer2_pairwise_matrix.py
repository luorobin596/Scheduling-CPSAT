"""Layer 2 verification: Pairwise parameter-combination matrix with fixed 1/2/2 targets (CPF-REQ-031-L2).

Prerequisites:
  - 2026-12-02-optimize-ratio-dispersion-convergence (CPF-REQ-029)
  - 2026-12-01-backend-scenario-matrix-testing

Fixed weekly targets: 1 AC / 2 other late / 2 early (Mon-Fri).
Outputs: openspec/changes/2026-12-02-verify-pairwise-clinic-matrix/layer2-report.json
"""

from __future__ import annotations

from copy import deepcopy
from datetime import date
from itertools import combinations, product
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
    ROLE_ORTHO,
    ROLE_REHAB,
    SHIFT_A,
    SHIFT_B,
    SHIFT_C,
    _add_peds_role_and_fixed,
    _base_ortho_config,
    _compute_shortfall,
    _month_open_dates,
    _sum_gap,
)

BUDGET_SECONDS = float(os.environ.get("LAYER2_BUDGET_SECONDS", "15.0"))
REPORT_PATH = (
    Path(__file__).resolve().parent.parent
    / "openspec"
    / "changes"
    / "2026-12-02-verify-pairwise-clinic-matrix"
    / "layer2-report.json"
)

SCALES = [(2, 3), (3, 4), (3, 5), (4, 6), (5, 7), (5, 8), (6, 9), (6, 10)]
ROLE_STRUCTURES = ["SINGLE_ORTHO", "DUAL_FIXED_SUB", "SHARED_DUAL"]
LEAVE_PROFILES = ["UNIFORM_LIGHT", "UNEVEN_CAPACITIES", "HEAVY_PARTIAL", "MIXED_UNSUBMITTED"]
CALENDAR_SHIFTS = ["STD_240", "UNEVEN_210_240_270", "SPECIAL_CLOSURE_1D", "WEEKEND_BOTH_CLOSED"]
MONTHS = ["2026-02", "2026-11", "2026-12"]


def _generate_pairwise_cases() -> list[tuple[str, tuple[int, int], str, str, str, str]]:
    """Deterministic greedy pairwise covering array achieving 100% 2-way coverage."""
    domains = [SCALES, ROLE_STRUCTURES, LEAVE_PROFILES, CALENDAR_SHIFTS, MONTHS]
    all_candidates = list(product(*domains))
    uncovered: set[tuple[int, Any, int, Any]] = set()
    for i, j in combinations(range(len(domains)), 2):
        for vi in domains[i]:
            for vj in domains[j]:
                uncovered.add((i, vi, j, vj))

    chosen: list[tuple[Any, ...]] = []
    while uncovered:
        best_cand = None
        best_gain = -1
        for cand in all_candidates:
            gain = 0
            for i, j in combinations(range(len(domains)), 2):
                if (i, cand[i], j, cand[j]) in uncovered:
                    gain += 1
            if gain > best_gain:
                best_gain = gain
                best_cand = cand
        assert best_cand is not None and best_gain > 0
        chosen.append(best_cand)
        for i, j in combinations(range(len(domains)), 2):
            uncovered.discard((i, best_cand[i], j, best_cand[j]))

    return [
        (f"L2-{idx:02d}", row[0], row[1], row[2], row[3], row[4])
        for idx, row in enumerate(chosen, start=1)
    ]


PAIRWISE_CASES = _generate_pairwise_cases()


def _build_pairwise_config(
    case_idx: int,
    scale: tuple[int, int],
    role_structure: str,
    leave_profile: str,
    calendar_shift: str,
    month: str,
) -> dict[str, Any]:
    n, staff_count = scale
    closed_weekdays = [0, 6] if calendar_shift == "WEEKEND_BOTH_CLOSED" else [0]
    paid_minutes = (210, 240, 270) if calendar_shift == "UNEVEN_210_240_270" else (240, 240, 240)
    closed_dates: list[str] = []
    if calendar_shift == "SPECIAL_CLOSURE_1D":
        # Pick a mid-month weekday (Friday-like) that exists in 02/11/12
        open_wds = [d for d in _month_open_dates(month, set(closed_weekdays)) if date.fromisoformat(d).weekday() == 4]
        closed_dates = [open_wds[len(open_wds) // 2]]

    cfg = _base_ortho_config(
        month=month,
        n=n,
        staff_count=staff_count,
        leave_days=0,
        closed_dates=closed_dates,
        closed_weekdays=closed_weekdays,
        paid_minutes=paid_minutes,
        applicable_weekdays=[1, 2, 3, 4, 5],
        ac_target=1,
        other_late_target=2,
        early_target=2,
    )

    if role_structure == "DUAL_FIXED_SUB":
        qual = (0, 1, 2) if staff_count >= 6 else (0, 1)
        _add_peds_role_and_fixed(cfg, qualified_indices=qual, allow_substitution=True)
    elif role_structure == "SHARED_DUAL":
        weekly = deepcopy(cfg["calendar"]["weeklyOpen"])
        cfg["roles"] = [
            {"roleId": ROLE_ORTHO, "name": "骨科", "weeklyOpen": deepcopy(weekly)},
            {"roleId": ROLE_REHAB, "name": "復健", "weeklyOpen": deepcopy(weekly)},
        ]
        rehab_count = max(2, (staff_count + 1) // 2)
        for i, s in enumerate(cfg["staff"]):
            s["roleIds"] = [ROLE_ORTHO, ROLE_REHAB] if i < rehab_count else [ROLE_ORTHO]
        shared_slots = []
        for entry in weekly:
            wd = entry["weekday"]
            for sid in entry["shiftIds"]:
                cnt = max(1, n - 1) if (wd == 6 and sid == SHIFT_B) else n
                shared_slots.append(
                    {
                        "weekday": wd,
                        "shiftId": sid,
                        "targetCount": cnt,
                        "minimumFullTime": 1,
                        "maximumCount": cnt,
                        "roleRequirements": [
                            {"roleId": ROLE_ORTHO, "minimumCount": 0, "maximumCount": cnt},
                            {"roleId": ROLE_REHAB, "minimumCount": 1, "maximumCount": max(1, cnt - 1)},
                        ],
                    }
                )
        cfg["coverage"] = {"countingMode": "SHARED", "slots": shared_slots, "dailyDistinctMinimums": []}
        cfg["roleBindings"] = {"extraRoleIds": [ROLE_ORTHO, ROLE_REHAB], "specialPairRoleId": ROLE_ORTHO}

    open_dates = _month_open_dates(month, set(closed_weekdays), set(closed_dates))
    weekdays = [d for d in open_dates if date.fromisoformat(d).weekday() < 5]
    rnd = random.Random(1000 + case_idx)

    # Avoid simultaneous leave of all peds-qualified staff on fixed peds days (Mon/Wed/Thu) for valid inputs
    peds_wds = {0, 2, 3}  # date.weekday(): Mon=0, Wed=2, Thu=3
    reqs: list[dict[str, Any]] = []
    if leave_profile == "UNIFORM_LIGHT":
        per_staff = 2 if staff_count <= 4 else 3
        used_day_counts: dict[str, int] = {}
        max_same_day = max(1, staff_count - 2)
        for i in range(staff_count):
            pool = [d for d in open_dates if used_day_counts.get(d, 0) < max_same_day]
            if role_structure == "DUAL_FIXED_SUB" and i == 1:
                pool = [d for d in pool if date.fromisoformat(d).weekday() not in peds_wds]
            chosen = sorted(rnd.sample(pool, min(per_staff, len(pool))))
            for d in chosen:
                used_day_counts[d] = used_day_counts.get(d, 0) + 1
            reqs.append(
                {
                    "staffId": cfg["staff"][i]["staffId"],
                    "submissionState": "SUBMITTED",
                    "days": [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in chosen],
                }
            )
    elif leave_profile == "UNEVEN_CAPACITIES":
        # Distinct leave counts so staff have heterogeneous capacities (stresses L03/L04)
        base_counts = [0, 4, 6, 8, 10, 2, 5, 7, 9, 3]
        used_day_counts = {}
        max_same_day = max(1, staff_count - 2)
        for i in range(staff_count):
            cnt = min(base_counts[i % len(base_counts)], max(0, len(open_dates) - 10))
            if staff_count <= 3:
                cnt = min(cnt, 4)
            pool = [d for d in open_dates if used_day_counts.get(d, 0) < max_same_day]
            if role_structure == "DUAL_FIXED_SUB" and i == 1:
                pool = [d for d in pool if date.fromisoformat(d).weekday() not in peds_wds]
            chosen = sorted(rnd.sample(pool, min(cnt, len(pool)))) if cnt > 0 else []
            for d in chosen:
                used_day_counts[d] = used_day_counts.get(d, 0) + 1
            reqs.append(
                {
                    "staffId": cfg["staff"][i]["staffId"],
                    "submissionState": "SUBMITTED",
                    "days": [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in chosen],
                }
            )
    elif leave_profile == "HEAVY_PARTIAL":
        shifts_cycle = [SHIFT_A, SHIFT_B, SHIFT_C]
        for i in range(staff_count):
            pool = weekdays if not (role_structure == "DUAL_FIXED_SUB" and i < 2) else [
                d for d in weekdays if date.fromisoformat(d).weekday() not in peds_wds
            ]
            chosen = sorted(rnd.sample(pool, min(4, len(pool))))
            days = [
                {"date": d, "kind": "PARTIAL_OFF", "offShiftIds": [shifts_cycle[(i + k) % 3]]}
                for k, d in enumerate(chosen)
            ]
            reqs.append({"staffId": cfg["staff"][i]["staffId"], "submissionState": "SUBMITTED", "days": days})
    else:  # MIXED_UNSUBMITTED
        unsub_count = max(1, staff_count // 3)
        used_day_counts = {}
        max_same_day = max(1, staff_count - 2)
        for i in range(staff_count):
            if i >= staff_count - unsub_count:
                reqs.append({"staffId": cfg["staff"][i]["staffId"], "submissionState": "NOT_SUBMITTED", "days": []})
            else:
                pool = [d for d in open_dates if used_day_counts.get(d, 0) < max_same_day]
                if role_structure == "DUAL_FIXED_SUB" and i == 1:
                    pool = [d for d in pool if date.fromisoformat(d).weekday() not in peds_wds]
                chosen = sorted(rnd.sample(pool, min(3, len(pool))))
                for d in chosen:
                    used_day_counts[d] = used_day_counts.get(d, 0) + 1
                reqs.append(
                    {
                        "staffId": cfg["staff"][i]["staffId"],
                        "submissionState": "SUBMITTED",
                        "days": [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in chosen],
                    }
                )

    cfg["requests"] = reqs
    return cfg


@pytest.fixture(scope="module")
def l2_records():
    records: list[dict[str, Any]] = []
    yield records
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


@pytest.mark.parametrize(
    ("case_id", "scale", "role_structure", "leave_profile", "calendar_shift", "month"),
    PAIRWISE_CASES,
    ids=[c[0] for c in PAIRWISE_CASES],
)
def test_layer2_pairwise_case(l2_records, case_id, scale, role_structure, leave_profile, calendar_shift, month):
    idx = int(case_id.split("-")[1])
    cfg = _build_pairwise_config(idx, scale, role_structure, leave_profile, calendar_shift, month)
    n, staff_count = scale
    budget = max(BUDGET_SECONDS, 22.0) if n >= 5 else BUDGET_SECONDS
    t0 = time.monotonic()
    res = solve_full_month(cfg, seed=0, total_budget_seconds=budget)
    elapsed = round(time.monotonic() - t0, 2)

    rec: dict[str, Any] = {
        "case_id": case_id,
        "n": n,
        "staff": staff_count,
        "role_structure": role_structure,
        "leave_profile": leave_profile,
        "calendar_shift": calendar_shift,
        "month": month,
        "budget_s": budget,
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
        "diagnostics": [d.code for d in res.diagnostics],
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

    l2_records.append(rec)
