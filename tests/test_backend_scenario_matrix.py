"""Backend-only multi-scenario scheduling capability matrix tests (CPF-REQ-028).

Covers Groups A–F defined in:
  openspec/changes/2026-12-01-backend-scenario-matrix-testing/design.md

Strictly tests the pure backend two-stage engine (`solve_full_month`, independent
`violations`, `score`, and `Configuration` contract validation) with zero frontend,
HTTP API, SQLite, reporting, or mail dependencies.

Run:
  MATRIX_BUDGET_SECONDS=25 uv run pytest tests/test_backend_scenario_matrix.py -v -s
"""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import date
import json
import os
from pathlib import Path
import random
import time
from typing import Any
from uuid import UUID

from pydantic import ValidationError
import pytest

from scheduling.backfill import solve_full_month
from scheduling.contracts import Configuration, IndependentSlot
from scheduling.scoring import score as independent_score
from scheduling.validation import violations
from tests.conftest import uid


# ---------------------------------------------------------------------------
# Deterministic IDs (mirroring docs/clinic-profile.md structure)
# ---------------------------------------------------------------------------

SHIFT_A = uid(8101)  # 早 08:00-12:00
SHIFT_B = uid(8102)  # 午 13:30-17:30
SHIFT_C = uid(8103)  # 晚 17:30-21:30

ROLE_ORTHO = uid(8201)  # 骨科
ROLE_PEDS = uid(8202)   # 小兒
ROLE_REHAB = uid(8203)  # 復健（用於多職務情境）

BUDGET_SECONDS = float(os.environ.get("MATRIX_BUDGET_SECONDS", "25.0"))
REPORT_DIR = Path(
    os.environ.get(
        "MATRIX_REPORT_DIR",
        str(
            Path(__file__).resolve().parent.parent
            / "openspec"
            / "changes"
            / "archive"
            / "2026-12-01-backend-scenario-matrix-testing"
        ),
    )
)


# ---------------------------------------------------------------------------
# Pure-backend configuration builders
# ---------------------------------------------------------------------------


def _month_open_dates(month: str, closed_weekdays: set[int], closed_dates: set[str] = frozenset()) -> list[str]:
    year, mon = map(int, month.split("-"))
    out: list[str] = []
    for day in range(1, 32):
        try:
            d = date(year, mon, day)
        except ValueError:
            break
        wd = (d.weekday() + 1) % 7  # 0=Sun .. 6=Sat
        ds = d.isoformat()
        if wd not in closed_weekdays and ds not in closed_dates:
            out.append(ds)
    return out


def _base_ortho_config(
    *,
    month: str = "2026-12",
    n: int = 3,
    staff_count: int = 5,
    leave_days: int = 3,
    leave_seed: int = 7,
    closed_dates: list[str] | None = None,
    closed_weekdays: list[int] | None = None,
    paid_minutes: tuple[int, int, int] = (240, 240, 240),
    applicable_weekdays: list[int] | None = None,
    ac_target: int = 1,
    other_late_target: int = 2,
    early_target: int = 2,
) -> dict[str, Any]:
    """Build a pure-backend orthopedics clinic configuration parameterized by demand N and headcount."""
    closed_wds = list(closed_weekdays) if closed_weekdays is not None else [0]
    open_weekdays = [wd for wd in range(1, 7) if wd not in closed_wds]
    weekly_open = []
    for wd in open_weekdays:
        sids = [SHIFT_A, SHIFT_B] if wd == 6 else [SHIFT_A, SHIFT_B, SHIFT_C]
        weekly_open.append({"weekday": wd, "shiftIds": sids})

    slots: list[dict[str, Any]] = []
    for entry in weekly_open:
        wd = entry["weekday"]
        for sid in entry["shiftIds"]:
            cnt = max(1, n - 1) if (wd == 6 and sid == SHIFT_B) else n
            slots.append(
                {
                    "weekday": wd,
                    "shiftId": sid,
                    "roleId": ROLE_ORTHO,
                    "targetCount": cnt,
                    "minimumFullTime": 1,
                    "maximumCount": cnt,
                }
            )

    daily_distinct = [
        {"weekday": wd, "roleId": ROLE_ORTHO, "minimumCount": min(2, n)}
        for wd in open_weekdays
        if wd in (1, 2, 3, 4, 5)
    ]

    staff = [
        {
            "staffId": uid(8500 + i),
            "employeeNumber": i + 1,
            "name": f"FT{i + 1:03d}",
            "employmentType": "FT",
            "roleIds": [ROLE_ORTHO],
            "availableWeekly": deepcopy(weekly_open),
        }
        for i in range(staff_count)
    ]

    c_dates = list(closed_dates or [])
    open_dates = _month_open_dates(month, set(closed_wds), set(c_dates))
    rnd = random.Random(leave_seed)
    requests: list[dict[str, Any]] = []
    for i in range(staff_count):
        chosen = sorted(rnd.sample(open_dates, min(leave_days, len(open_dates)))) if leave_days > 0 else []
        requests.append(
            {
                "staffId": uid(8500 + i),
                "submissionState": "SUBMITTED",
                "days": [{"date": ds, "kind": "FULL_OFF", "offShiftIds": []} for ds in chosen],
            }
        )

    app_wds = list(applicable_weekdays) if applicable_weekdays is not None else [1, 2, 3, 4, 5]
    return {
        "schemaVersion": 1,
        "calendar": {"timezone": "Asia/Taipei", "closedWeekdays": closed_wds, "weeklyOpen": weekly_open},
        "shifts": [
            {"shiftId": SHIFT_A, "name": "早", "startTime": "08:00", "endTime": "12:00", "paidMinutes": paid_minutes[0]},
            {"shiftId": SHIFT_B, "name": "午", "startTime": "13:30", "endTime": "17:30", "paidMinutes": paid_minutes[1]},
            {"shiftId": SHIFT_C, "name": "晚", "startTime": "17:30", "endTime": "21:30", "paidMinutes": paid_minutes[2]},
        ],
        "roles": [{"roleId": ROLE_ORTHO, "name": "骨科", "weeklyOpen": deepcopy(weekly_open)}],
        "coverage": {
            "countingMode": "INDEPENDENT",
            "slots": slots,
            "dailyDistinctMinimums": daily_distinct,
        },
        "staff": staff,
        "fixedAssignments": [],
        "period": {"month": month, "closedDates": c_dates},
        "requests": requests,
        "mode": "COMFORT",
        "roleBindings": {"extraRoleIds": [ROLE_ORTHO], "specialPairRoleId": ROLE_ORTHO},
        "comfortPolicy": {
            "applicableWeekdays": app_wds,
            "acTarget": ac_target,
            "otherLateTarget": other_late_target,
            "earlyTarget": early_target,
            "patternMapping": {
                "late": [[SHIFT_A, SHIFT_C], [SHIFT_B, SHIFT_C], [SHIFT_C]],
                "early": [[SHIFT_A, SHIFT_B], [SHIFT_A], [SHIFT_B]],
                "combination": [SHIFT_A, SHIFT_C],
                "other": [[SHIFT_B, SHIFT_C], [SHIFT_A, SHIFT_B]],
            },
        },
        "presentation": {"roleTextColors": {}, "sourceColors": {}},
    }


def _add_peds_role_and_fixed(
    cfg: dict[str, Any],
    *,
    qualified_indices: tuple[int, ...] = (1, 2),
    allow_substitution: bool = True,
) -> dict[str, Any]:
    """Attach the approved pediatrics role (Mon C, Wed C, Thu B, Thu C) and fixed assignments."""
    peds_weekly_open = [
        {"weekday": 1, "shiftIds": [SHIFT_C]},
        {"weekday": 3, "shiftIds": [SHIFT_C]},
        {"weekday": 4, "shiftIds": [SHIFT_B, SHIFT_C]},
    ]
    cfg["roles"].append({"roleId": ROLE_PEDS, "name": "小兒", "weeklyOpen": peds_weekly_open})
    for wd, sid in ((1, SHIFT_C), (3, SHIFT_C), (4, SHIFT_B), (4, SHIFT_C)):
        cfg["coverage"]["slots"].append(
            {
                "weekday": wd,
                "shiftId": sid,
                "roleId": ROLE_PEDS,
                "targetCount": 1,
                "minimumFullTime": 1,
                "maximumCount": 1,
            }
        )
    for idx in qualified_indices:
        cfg["staff"][idx]["roleIds"] = [ROLE_ORTHO, ROLE_PEDS]
    s_first = cfg["staff"][qualified_indices[0]]["staffId"]
    s_second = cfg["staff"][qualified_indices[1]]["staffId"]
    cfg["fixedAssignments"] = [
        {
            "templateId": uid(8601),
            "weekday": 1,
            "shiftId": SHIFT_C,
            "roleId": ROLE_PEDS,
            "staffId": s_second,
            "allowSubstitution": allow_substitution,
        },
        {
            "templateId": uid(8602),
            "weekday": 3,
            "shiftId": SHIFT_C,
            "roleId": ROLE_PEDS,
            "staffId": s_first,
            "allowSubstitution": allow_substitution,
        },
        {
            "templateId": uid(8603),
            "weekday": 4,
            "shiftId": SHIFT_B,
            "roleId": ROLE_PEDS,
            "staffId": s_first,
            "allowSubstitution": allow_substitution,
        },
        {
            "templateId": uid(8604),
            "weekday": 4,
            "shiftId": SHIFT_C,
            "roleId": ROLE_PEDS,
            "staffId": s_second,
            "allowSubstitution": allow_substitution,
        },
    ]
    return cfg


def _clinic_december_2026_real_requests(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Actual 2026-12 leave requests from docs/clinic-profile.md for 5 staff."""
    s1, s2, s3, s4, s5 = (s["staffId"] for s in cfg["staff"][:5])
    return [
        {
            "staffId": s1,
            "submissionState": "SUBMITTED",
            "days": [
                {"date": "2026-12-04", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
                {"date": "2026-12-05", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-12-07", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_A]},
                {"date": "2026-12-11", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
                {"date": "2026-12-12", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-12-16", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
                {"date": "2026-12-19", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_B]},
                {"date": "2026-12-21", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-12-22", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_A]},
                {"date": "2026-12-23", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
                {"date": "2026-12-28", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
                {"date": "2026-12-31", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
            ],
        },
        {
            "staffId": s2,
            "submissionState": "SUBMITTED",
            "days": [
                {"date": "2026-12-24", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
                {"date": "2026-12-26", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-12-31", "kind": "FULL_OFF", "offShiftIds": []},
            ],
        },
        {
            "staffId": s3,
            "submissionState": "SUBMITTED",
            "days": [
                {"date": "2026-12-02", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
                {"date": "2026-12-04", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
                {"date": "2026-12-08", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_A]},
                {"date": "2026-12-09", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-12-15", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_B]},
                {"date": "2026-12-16", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
                {"date": "2026-12-18", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
                {"date": "2026-12-19", "kind": "FULL_OFF", "offShiftIds": []},
            ],
        },
        {
            "staffId": s4,
            "submissionState": "SUBMITTED",
            "days": [
                {"date": "2026-12-05", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-12-09", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-12-14", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-12-26", "kind": "FULL_OFF", "offShiftIds": []},
            ],
        },
        {
            "staffId": s5,
            "submissionState": "SUBMITTED",
            "days": [
                {"date": "2026-12-12", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-12-14", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-12-28", "kind": "FULL_OFF", "offShiftIds": []},
            ],
        },
    ]


# ---------------------------------------------------------------------------
# Metrics extraction, independent verification, and report recorder
# ---------------------------------------------------------------------------


def _sum_gap(actual: tuple[tuple[int, ...], ...], target: tuple[tuple[int, ...], ...]) -> int:
    return sum(max(0, t - a) for ra, rt in zip(actual, target, strict=True) for a, t in zip(ra, rt, strict=True))


def _compute_shortfall(
    config: Configuration,
    days,
    assignments,
    role_closures,
) -> tuple[int, int]:
    """Return (shortfall_person_shifts, total_target_person_shifts) over open in-month days."""
    closed_cells = {(rc.date, rc.shift_id, rc.role_id) for rc in role_closures}
    counts_by_shift_role = Counter((a.date, a.shift_id, a.role_id) for a in assignments)
    counts_by_shift = Counter((a.date, a.shift_id) for a in assignments)

    shortfall = 0
    total_target = 0
    for d in days:
        if not d.in_month or not d.counts_for_month_metrics or not d.open_shifts:
            continue
        for slot in config.coverage.slots:
            if slot.weekday != d.weekday or slot.shift_id not in d.open_shifts:
                continue
            if isinstance(slot, IndependentSlot):
                if (d.date, slot.shift_id, slot.role_id) in closed_cells:
                    continue
                total_target += slot.target_count
                filled = counts_by_shift_role.get((d.date, slot.shift_id, slot.role_id), 0)
                shortfall += max(0, slot.target_count - filled)
            else:
                total_target += slot.target_count
                filled = counts_by_shift.get((d.date, slot.shift_id), 0)
                shortfall += max(0, slot.target_count - filled)
    return shortfall, total_target


def _run_and_verify(
    records: list[dict[str, Any]],
    *,
    case_id: str,
    group: str,
    description: str,
    cfg: dict[str, Any],
    expect_feasible: bool | None = True,
    budget_seconds: float | None = None,
):
    """Execute full two-stage solve, enforce independent verification, and record metrics."""
    budget = BUDGET_SECONDS if budget_seconds is None else budget_seconds
    t0 = time.monotonic()
    res = solve_full_month(cfg, seed=0, total_budget_seconds=budget)
    elapsed = round(time.monotonic() - t0, 2)

    rec: dict[str, Any] = {
        "case_id": case_id,
        "group": group,
        "description": description,
        "status": res.status,
        "elapsed_s": elapsed,
        "proven_prefix": 0,
        "normal_shortfall": None,
        "final_shortfall": None,
        "total_target": None,
        "backfill_count": 0,
        "late_gap": None,
        "ac_gap": None,
        "early_gap": None,
        "singles_r": None,
        "ratio_r_pct": None,
        "final_hours_range": None,
        "role_closures": 0,
        "independent_violations": 0,
        "diagnostics": [d.code for d in res.diagnostics],
    }

    if res.status in ("OPTIMAL", "FEASIBLE"):
        assert res.normal_snapshot is not None
        assert res.final_snapshot is not None
        assert res.validation_errors == (), f"{case_id} validation_errors={res.validation_errors}"

        ns = res.normal_snapshot
        fs = res.final_snapshot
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

        recomputed_score = independent_score(ns.metrics)
        assert recomputed_score == ns.score, f"{case_id} score mismatch"

        norm_short, total_target = _compute_shortfall(
            res.month_input.config, res.month_input.days, ns.actual_assignments, ns.role_closures
        )
        final_short, _ = _compute_shortfall(
            res.month_input.config, res.month_input.days, fs.assignments, ns.role_closures
        )
        assert final_short <= norm_short, f"{case_id} backfill increased shortfall: {norm_short} -> {final_short}"

        final_hours = [round(s.final_minutes / 60.0, 2) for s in fs.staff_summaries]
        ratio_r_pct = round(float(ns.score[2]) * 100.0, 2)

        rec.update(
            {
                "proven_prefix": ns.proven_prefix,
                "normal_shortfall": norm_short,
                "final_shortfall": final_short,
                "total_target": total_target,
                "backfill_count": len(fs.backfill_assignments),
                "late_gap": _sum_gap(ns.metrics.late, ns.metrics.late_targets),
                "ac_gap": _sum_gap(ns.metrics.ac, ns.metrics.ac_targets),
                "early_gap": _sum_gap(ns.metrics.early, ns.metrics.early_targets),
                "singles_r": int(ns.score[0]),
                "ratio_r_pct": ratio_r_pct,
                "final_hours_range": f"{min(final_hours):g}-{max(final_hours):g}",
                "role_closures": len(ns.role_closures),
            }
        )
    else:
        assert res.normal_snapshot is None
        assert res.final_snapshot is None

    records.append(rec)

    if expect_feasible is True:
        assert res.status in ("OPTIMAL", "FEASIBLE"), f"{case_id} unexpected status={res.status} diag={res.diagnostics}"
    elif expect_feasible is False:
        assert res.status in ("INFEASIBLE", "NO_SOLUTION_FOUND"), f"{case_id} expected infeasible, got {res.status}"
        assert res.diagnostics, f"{case_id} infeasible result must include diagnostics"

    return res


@pytest.fixture(scope="module")
def matrix_records():
    records: list[dict[str, Any]] = []
    yield records
    if not records:
        return
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    json_path = REPORT_DIR / "matrix-report.json"
    md_path = REPORT_DIR / "matrix-report.md"
    json_path.write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# 後端多情境排班運算測試矩陣報告",
        "",
        f"- 單情境預設預算：`{BUDGET_SECONDS:g}` 秒",
        f"- 總執行情境數：`{len(records)}`",
        "",
        "| 編號 | 群組 | 情境說明 | 狀態 | 已證層 | 耗時(s) | 正常→最終缺班 | 回補 | 週目標缺口(晚/AC/早) | 單節R | 達成率R(%) | 最終工時(h) | 診斷 |",
        "|---|---|---|---|---:|---:|---|---:|---|---:|---:|---|---|",
    ]
    for r in records:
        short = (
            f"{r['normal_shortfall']}→{r['final_shortfall']}/{r['total_target']}"
            if r["total_target"] is not None
            else "—"
        )
        gaps = f"{r['late_gap']}/{r['ac_gap']}/{r['early_gap']}" if r["late_gap"] is not None else "—"
        proven = f"{r['proven_prefix']}/19" if r["status"] in ("OPTIMAL", "FEASIBLE") else "—"
        singles_r = str(r["singles_r"]) if r["singles_r"] is not None else "—"
        ratio_r = f"{r['ratio_r_pct']:.2f}" if r["ratio_r_pct"] is not None else "—"
        hrs = r["final_hours_range"] or "—"
        diag = ",".join(r["diagnostics"]) if r["diagnostics"] else "—"
        lines.append(
            f"| {r['case_id']} | {r['group']} | {r['description']} | {r['status']} | {proven} | {r['elapsed_s']} | "
            f"{short} | {r['backfill_count']} | {gaps} | {singles_r} | {ratio_r} | {hrs} | {diag} |"
        )
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Group A: Staffing supply-demand & backfill effectiveness (N=2..6)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("case_id", "n", "staff", "seed", "expect_feasible"),
    [
        ("A1", 2, 3, 7, True),
        ("A2", 2, 3, 11, None),  # Low headcount sensitive to leave overlap; observe feasible vs safe infeasible
        ("A3", 3, 4, 7, True),
        ("A4", 3, 5, 7, True),
        ("A5", 4, 6, 7, True),
        ("A6", 4, 7, 7, True),
        ("A7", 5, 7, 7, True),
        ("A8", 5, 8, 7, True),
        ("A9a", 6, 9, 7, True),
        ("A9b", 6, 10, 7, True),
    ],
)
def test_group_a_staffing_and_backfill(matrix_records, case_id, n, staff, seed, expect_feasible):
    cfg = _base_ortho_config(n=n, staff_count=staff, leave_days=3, leave_seed=seed)
    _run_and_verify(
        matrix_records,
        case_id=case_id,
        group="A",
        description=f"N={n} / {staff}人 / seed={seed}",
        cfg=cfg,
        expect_feasible=expect_feasible,
    )


# ---------------------------------------------------------------------------
# Group B: Leave patterns & capacity heterogeneity
# ---------------------------------------------------------------------------


def test_group_b1_uneven_leave_capacities(matrix_records):
    cfg = _base_ortho_config(n=3, staff_count=5, leave_days=0)
    open_dates = _month_open_dates("2026-12", {0})
    leave_counts = (0, 5, 7, 9, 12)
    rnd = random.Random(31)
    cfg["requests"] = [
        {
            "staffId": cfg["staff"][i]["staffId"],
            "submissionState": "SUBMITTED",
            "days": [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in sorted(rnd.sample(open_dates, cnt))],
        }
        for i, cnt in enumerate(leave_counts)
    ]
    res = _run_and_verify(
        matrix_records,
        case_id="B1",
        group="B",
        description="高度不均排休(0/5/7/9/12天)",
        cfg=cfg,
        expect_feasible=True,
    )
    assert len(set(res.normal_snapshot.metrics.capacities)) == 5


def test_group_b2_heavy_partial_off(matrix_records):
    cfg = _base_ortho_config(n=3, staff_count=5, leave_days=0)
    weekdays = [d for d in _month_open_dates("2026-12", {0}) if date.fromisoformat(d).weekday() < 5]
    shifts_cycle = [SHIFT_A, SHIFT_B, SHIFT_C]
    reqs = []
    for i in range(5):
        days = []
        for k in range(5):
            ds = weekdays[(i * 4 + k * 3) % len(weekdays)]
            if not any(x["date"] == ds for x in days):
                days.append({"date": ds, "kind": "PARTIAL_OFF", "offShiftIds": [shifts_cycle[(i + k) % 3]]})
        reqs.append({"staffId": cfg["staff"][i]["staffId"], "submissionState": "SUBMITTED", "days": days})
    cfg["requests"] = reqs
    _run_and_verify(
        matrix_records,
        case_id="B2",
        group="B",
        description="大量半日休(每人5天混A/B/C)",
        cfg=cfg,
        expect_feasible=True,
    )


def test_group_b3_concentrated_overlap_leave(matrix_records):
    cfg = _base_ortho_config(n=3, staff_count=5, leave_days=0)
    # 3 staff take leave heavily in week 2 (2026-12-07..12) with partial overlap
    overlap_days = [
        ["2026-12-07", "2026-12-08", "2026-12-09"],
        ["2026-12-08", "2026-12-09", "2026-12-10"],
        ["2026-12-09", "2026-12-10", "2026-12-11"],
        ["2026-12-14", "2026-12-15"],
        ["2026-12-21", "2026-12-22"],
    ]
    cfg["requests"] = [
        {
            "staffId": cfg["staff"][i]["staffId"],
            "submissionState": "SUBMITTED",
            "days": [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in ds],
        }
        for i, ds in enumerate(overlap_days)
    ]
    _run_and_verify(
        matrix_records,
        case_id="B3",
        group="B",
        description="集中撞期排休(第2週3人重疊)",
        cfg=cfg,
        expect_feasible=None,
    )


def test_group_b4_mixed_submission_states(matrix_records):
    cfg = _base_ortho_config(n=3, staff_count=5, leave_days=3, leave_seed=7)
    for i in (3, 4):
        cfg["requests"][i] = {
            "staffId": cfg["staff"][i]["staffId"],
            "submissionState": "NOT_SUBMITTED",
            "days": [],
        }
    res = _run_and_verify(
        matrix_records,
        case_id="B4",
        group="B",
        description="混用SUBMITTED(3)與NOT_SUBMITTED(2)",
        cfg=cfg,
        expect_feasible=True,
    )
    # Unsubmitted staff still get system pre-rest allowance in 2026-12 (4 Saturdays => 4 days)
    for i in (3, 4):
        sid = UUID(cfg["staff"][i]["staffId"])
        assert len(res.month_input.rest_plans[sid].rest_dates) > 0


# ---------------------------------------------------------------------------
# Group C: Multi-role, fixed assignments, substitution & shared counting
# ---------------------------------------------------------------------------


def test_group_c1_clinic_dual_role_baseline(matrix_records):
    cfg = _base_ortho_config(n=3, staff_count=5, leave_days=0)
    _add_peds_role_and_fixed(cfg, qualified_indices=(1, 2), allow_substitution=True)
    cfg["requests"] = _clinic_december_2026_real_requests(cfg)
    _run_and_verify(
        matrix_records,
        case_id="C1",
        group="C",
        description="現行診所雙職務(骨科+小兒4固定班)",
        cfg=cfg,
        expect_feasible=True,
    )


def test_group_c2a_substitution_conflict_infeasible(matrix_records):
    cfg = _base_ortho_config(n=3, staff_count=5, leave_days=0)
    _add_peds_role_and_fixed(cfg, qualified_indices=(1, 2), allow_substitution=True)
    # Both peds-qualified staff take full leave on Monday 2026-12-07 (fixed peds shift)
    cfg["requests"][1]["days"] = [{"date": "2026-12-07", "kind": "FULL_OFF", "offShiftIds": []}]
    cfg["requests"][2]["days"] = [{"date": "2026-12-07", "kind": "FULL_OFF", "offShiftIds": []}]
    _run_and_verify(
        matrix_records,
        case_id="C2a",
        group="C",
        description="固定班代理人同日全休(允許代班→無解)",
        cfg=cfg,
        expect_feasible=False,
    )


def test_group_c2b_substitution_disabled_triggers_role_closure(matrix_records):
    cfg = _base_ortho_config(n=3, staff_count=5, leave_days=0)
    _add_peds_role_and_fixed(cfg, qualified_indices=(1, 2), allow_substitution=False)
    cfg["requests"][1]["days"] = [{"date": "2026-12-07", "kind": "FULL_OFF", "offShiftIds": []}]
    cfg["requests"][2]["days"] = [{"date": "2026-12-07", "kind": "FULL_OFF", "offShiftIds": []}]
    res = _run_and_verify(
        matrix_records,
        case_id="C2b",
        group="C",
        description="固定班代理人同日全休(不代班→職務停開)",
        cfg=cfg,
        expect_feasible=True,
    )
    assert len(res.normal_snapshot.role_closures) >= 1


def test_group_c3_shared_counting_mode(matrix_records):
    cfg = _base_ortho_config(n=3, staff_count=5, leave_days=3, leave_seed=7)
    weekly = deepcopy(cfg["calendar"]["weeklyOpen"])
    cfg["roles"] = [
        {"roleId": ROLE_ORTHO, "name": "骨科", "weeklyOpen": deepcopy(weekly)},
        {"roleId": ROLE_REHAB, "name": "復健", "weeklyOpen": deepcopy(weekly)},
    ]
    for i, s in enumerate(cfg["staff"]):
        s["roleIds"] = [ROLE_ORTHO, ROLE_REHAB] if i < 3 else [ROLE_ORTHO]
    shared_slots = []
    for entry in weekly:
        wd = entry["weekday"]
        for sid in entry["shiftIds"]:
            cnt = 2 if (wd == 6 and sid == SHIFT_B) else 3
            shared_slots.append(
                {
                    "weekday": wd,
                    "shiftId": sid,
                    "targetCount": cnt,
                    "minimumFullTime": 1,
                    "maximumCount": cnt,
                    "roleRequirements": [
                        {"roleId": ROLE_ORTHO, "minimumCount": 0, "maximumCount": cnt},
                        {"roleId": ROLE_REHAB, "minimumCount": 1, "maximumCount": 1},
                    ],
                }
            )
    cfg["coverage"] = {"countingMode": "SHARED", "slots": shared_slots, "dailyDistinctMinimums": []}
    cfg["roleBindings"] = {"extraRoleIds": [ROLE_ORTHO, ROLE_REHAB], "specialPairRoleId": ROLE_ORTHO}
    _run_and_verify(
        matrix_records,
        case_id="C3",
        group="C",
        description="SHARED共享計數模式(2職務共用需求)",
        cfg=cfg,
        expect_feasible=True,
    )


def test_group_c4_three_roles_uneven_qualifications(matrix_records):
    cfg = _base_ortho_config(n=3, staff_count=6, leave_days=2, leave_seed=9)
    weekly = deepcopy(cfg["calendar"]["weeklyOpen"])
    rehab_weekly = [{"weekday": wd, "shiftIds": [SHIFT_A, SHIFT_B]} for wd in (1, 2, 3, 4, 5)] + [
        {"weekday": 6, "shiftIds": [SHIFT_A]}
    ]
    peds_weekly = [{"weekday": 1, "shiftIds": [SHIFT_C]}, {"weekday": 4, "shiftIds": [SHIFT_C]}]
    cfg["roles"] = [
        {"roleId": ROLE_ORTHO, "name": "骨科", "weeklyOpen": deepcopy(weekly)},
        {"roleId": ROLE_REHAB, "name": "復健", "weeklyOpen": rehab_weekly},
        {"roleId": ROLE_PEDS, "name": "小兒", "weeklyOpen": peds_weekly},
    ]
    # 2 versatile staff (all 3 roles), 2 ortho+rehab, 2 ortho-only
    cfg["staff"][0]["roleIds"] = [ROLE_ORTHO, ROLE_REHAB, ROLE_PEDS]
    cfg["staff"][1]["roleIds"] = [ROLE_ORTHO, ROLE_REHAB, ROLE_PEDS]
    cfg["staff"][2]["roleIds"] = [ROLE_ORTHO, ROLE_REHAB]
    cfg["staff"][3]["roleIds"] = [ROLE_ORTHO, ROLE_REHAB]
    cfg["staff"][4]["roleIds"] = [ROLE_ORTHO]
    cfg["staff"][5]["roleIds"] = [ROLE_ORTHO]
    for entry in rehab_weekly:
        for sid in entry["shiftIds"]:
            cfg["coverage"]["slots"].append(
                {
                    "weekday": entry["weekday"],
                    "shiftId": sid,
                    "roleId": ROLE_REHAB,
                    "targetCount": 1,
                    "minimumFullTime": 1,
                    "maximumCount": 1,
                }
            )
    for wd in (1, 4):
        cfg["coverage"]["slots"].append(
            {
                "weekday": wd,
                "shiftId": SHIFT_C,
                "roleId": ROLE_PEDS,
                "targetCount": 1,
                "minimumFullTime": 1,
                "maximumCount": 1,
            }
        )
    _run_and_verify(
        matrix_records,
        case_id="C4",
        group="C",
        description="3職務資格不均(6人:2全職能/2雙職/2單職)",
        cfg=cfg,
        expect_feasible=True,
    )


# ---------------------------------------------------------------------------
# Group D: Calendar structure, special closures, uneven shift lengths
# ---------------------------------------------------------------------------


def test_group_d1a_single_special_closure(matrix_records):
    cfg = _base_ortho_config(n=3, staff_count=5, leave_days=3, leave_seed=7, closed_dates=["2026-12-25"])
    res = _run_and_verify(
        matrix_records,
        case_id="D1a",
        group="D",
        description="單日特殊休診(12/25)",
        cfg=cfg,
        expect_feasible=True,
    )
    assert all(a.date != date(2026, 12, 25) for a in res.final_snapshot.assignments)


def test_group_d1b_three_day_special_closure(matrix_records):
    closed = ["2026-12-23", "2026-12-24", "2026-12-25"]
    cfg = _base_ortho_config(n=3, staff_count=5, leave_days=2, leave_seed=7, closed_dates=closed)
    res = _run_and_verify(
        matrix_records,
        case_id="D1b",
        group="D",
        description="連假3日特殊休診(12/23-25)",
        cfg=cfg,
        expect_feasible=True,
    )
    closed_objs = {date.fromisoformat(ds) for ds in closed}
    assert all(a.date not in closed_objs for a in res.final_snapshot.assignments)


@pytest.mark.parametrize(("case_id", "month"), [("D2a", "2026-02"), ("D2b", "2026-11")])
def test_group_d2_different_month_lengths(matrix_records, case_id, month):
    cfg = _base_ortho_config(month=month, n=3, staff_count=5, leave_days=3, leave_seed=7)
    res = _run_and_verify(
        matrix_records,
        case_id=case_id,
        group="D",
        description=f"跨月邊界測試({month})",
        cfg=cfg,
        expect_feasible=True,
    )
    year, mon = map(int, month.split("-"))
    assert all(a.date.year == year and a.date.month == mon for a in res.final_snapshot.assignments)


def test_group_d3_uneven_shift_paid_minutes(matrix_records):
    cfg = _base_ortho_config(n=3, staff_count=5, leave_days=3, leave_seed=7, paid_minutes=(210, 240, 270))
    t0 = time.monotonic()
    with pytest.raises(ValidationError):
        Configuration.model_validate(cfg)
    matrix_records.append(
        {
            "case_id": "D3",
            "group": "D",
            "description": "非均等班長(早210/午240/晚270分→首版契約拒絕)",
            "status": "REJECTED",
            "elapsed_s": round(time.monotonic() - t0, 2),
            "proven_prefix": 0,
            "normal_shortfall": None,
            "final_shortfall": None,
            "total_target": None,
            "backfill_count": 0,
            "late_gap": None,
            "ac_gap": None,
            "early_gap": None,
            "singles_r": None,
            "ratio_r_pct": None,
            "final_hours_range": None,
            "role_closures": 0,
            "independent_violations": 0,
            "diagnostics": ["FIXED_SHIFT_240_REQUIRED"],
        }
    )


def test_group_d4_weekend_both_closed_zero_pre_rest(matrix_records):
    cfg = _base_ortho_config(n=3, staff_count=5, leave_days=2, leave_seed=7, closed_weekdays=[0, 6])
    res = _run_and_verify(
        matrix_records,
        case_id="D4",
        group="D",
        description="週六日皆固定休診(零預排休額度)",
        cfg=cfg,
        expect_feasible=True,
    )
    assert all(len(plan.rest_dates) == 0 for plan in res.month_input.rest_plans.values())
    assert len(res.final_snapshot.backfill_assignments) == 0


# ---------------------------------------------------------------------------
# Group E: Weekly targets & policy variations (valid sum <= len(applicable))
# ---------------------------------------------------------------------------


def test_group_e1a_late_heavy_valid_targets(matrix_records):
    # ac=2 + otherLate=2 + early=1 = 5 <= 5 applicable weekdays
    cfg = _base_ortho_config(
        n=3, staff_count=5, leave_days=3, leave_seed=7, ac_target=2, other_late_target=2, early_target=1
    )
    _run_and_verify(
        matrix_records,
        case_id="E1a",
        group="E",
        description="偏晚合理週目標(AC=2/晚=2/早=1,合5天)",
        cfg=cfg,
        expect_feasible=True,
    )


def test_group_e1b_relaxed_targets(matrix_records):
    cfg = _base_ortho_config(
        n=3, staff_count=5, leave_days=3, leave_seed=7, ac_target=1, other_late_target=1, early_target=1
    )
    _run_and_verify(
        matrix_records,
        case_id="E1b",
        group="E",
        description="放寬週目標(AC=1/晚=1/早=1,合3天)",
        cfg=cfg,
        expect_feasible=True,
    )


def test_group_e2_applicable_weekdays_include_saturday(matrix_records):
    cfg = _base_ortho_config(
        n=3, staff_count=5, leave_days=3, leave_seed=7, applicable_weekdays=[1, 2, 3, 4, 5, 6]
    )
    _run_and_verify(
        matrix_records,
        case_id="E2",
        group="E",
        description="週目標適用星期含週六([1..6])",
        cfg=cfg,
        expect_feasible=True,
    )


def test_group_e3_two_shift_clinic(matrix_records):
    cfg = _base_ortho_config(n=3, staff_count=5, leave_days=3, leave_seed=7, ac_target=1, other_late_target=2, early_target=2)
    # Remove afternoon shift B -> two-shift clinic (A=早, C=晚) on Mon-Sat (Sat C=2 so Sat slots=5 for 5 staff)
    cfg["shifts"] = [s for s in cfg["shifts"] if s["shiftId"] != SHIFT_B]
    weekly = [{"weekday": wd, "shiftIds": [SHIFT_A, SHIFT_C]} for wd in (1, 2, 3, 4, 5, 6)]
    cfg["calendar"]["weeklyOpen"] = weekly
    cfg["roles"][0]["weeklyOpen"] = deepcopy(weekly)
    for s in cfg["staff"]:
        s["availableWeekly"] = deepcopy(weekly)
    cfg["coverage"]["slots"] = [
        {
            "weekday": wd,
            "shiftId": sid,
            "roleId": ROLE_ORTHO,
            "targetCount": 2 if (wd == 6 and sid == SHIFT_C) else 3,
            "minimumFullTime": 1,
            "maximumCount": 2 if (wd == 6 and sid == SHIFT_C) else 3,
        }
        for entry in weekly
        for wd in (entry["weekday"],)
        for sid in entry["shiftIds"]
    ]
    cfg["roleBindings"]["specialPairRoleId"] = None
    cfg["comfortPolicy"]["patternMapping"] = {
        "late": [[SHIFT_A, SHIFT_C], [SHIFT_C]],
        "early": [[SHIFT_A]],
        "combination": [SHIFT_A, SHIFT_C],
        "other": [],
    }
    _run_and_verify(
        matrix_records,
        case_id="E3",
        group="E",
        description="兩班制診所(僅早A/晚C)",
        cfg=cfg,
        expect_feasible=True,
    )


# ---------------------------------------------------------------------------
# Group F: Composite stress & deliberate infeasible / unsupported boundaries
# ---------------------------------------------------------------------------


def test_group_f1_composite_large_clinic(matrix_records):
    cfg = _base_ortho_config(
        n=6, staff_count=10, leave_days=0, closed_dates=["2026-12-25"]
    )
    _add_peds_role_and_fixed(cfg, qualified_indices=(1, 2, 3), allow_substitution=True)
    open_dates = _month_open_dates("2026-12", {0}, {"2026-12-25"})
    rnd = random.Random(42)
    leave_counts = (1, 2, 2, 3, 3, 4, 4, 5, 6, 8)
    cfg["requests"] = [
        {
            "staffId": cfg["staff"][i]["staffId"],
            "submissionState": "SUBMITTED",
            "days": [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in sorted(rnd.sample(open_dates, cnt))],
        }
        for i, cnt in enumerate(leave_counts)
    ]
    _run_and_verify(
        matrix_records,
        case_id="F1",
        group="F",
        description="複合大場(N=6/10人+雙職務+不均休+特殊休診)",
        cfg=cfg,
        expect_feasible=True,
        budget_seconds=max(BUDGET_SECONDS, 40.0),
    )


def test_group_f2_ultra_tight_staffing(matrix_records):
    cfg = _base_ortho_config(n=3, staff_count=3, leave_days=2, leave_seed=7)
    _run_and_verify(
        matrix_records,
        case_id="F2",
        group="F",
        description="超緊人力(N=3/3人,供給~60%)",
        cfg=cfg,
        expect_feasible=None,
    )


def test_group_f3a_overstaffed_saturday_infeasible(matrix_records):
    # N=3 => Saturday capacity is 3+2=5, 6 FT staff with no Saturday leave cannot all work >=1 shift
    cfg = _base_ortho_config(n=3, staff_count=6, leave_days=0)
    _run_and_verify(
        matrix_records,
        case_id="F3a",
        group="F",
        description="故意不可行:人數超週六名額(N=3/6人)",
        cfg=cfg,
        expect_feasible=False,
    )


def test_group_f3b_required_shift_conflicts_availability(matrix_records):
    cfg = _base_ortho_config(n=3, staff_count=5, leave_days=0)
    # Staff 0 cannot work shift C on Mondays, but requests partial off A and B on Monday 2026-12-07 -> implies C required
    for entry in cfg["staff"][0]["availableWeekly"]:
        if entry["weekday"] == 1:
            entry["shiftIds"] = [SHIFT_A, SHIFT_B]
    cfg["requests"][0]["days"] = [
        {"date": "2026-12-07", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_A, SHIFT_B]}
    ]
    t0 = time.monotonic()
    rejected = False
    code = ""
    try:
        Configuration.model_validate(cfg)
        res = solve_full_month(cfg, seed=0, total_budget_seconds=10.0)
        rejected = res.status in ("INFEASIBLE", "NO_SOLUTION_FOUND")
        code = ",".join(d.code for d in res.diagnostics) or res.status
    except (ValidationError, ValueError) as exc:
        rejected = True
        code = type(exc).__name__
    matrix_records.append(
        {
            "case_id": "F3b",
            "group": "F",
            "description": "故意不可行:指定班撞常態不可用(CPF-REQ-002)",
            "status": "REJECTED" if rejected else "UNEXPECTED_ACCEPT",
            "elapsed_s": round(time.monotonic() - t0, 2),
            "proven_prefix": 0,
            "normal_shortfall": None,
            "final_shortfall": None,
            "total_target": None,
            "backfill_count": 0,
            "late_gap": None,
            "ac_gap": None,
            "early_gap": None,
            "singles_r": None,
            "ratio_r_pct": None,
            "final_hours_range": None,
            "role_closures": 0,
            "independent_violations": 0,
            "diagnostics": [code],
        }
    )
    assert rejected, "F3b must reject required-shift vs availability conflict"


def test_group_f3c_unsupported_excess_regular_closures(matrix_records):
    # Regular closed weekdays: Sun, Wed, Sat (exceeds weekend count -> UNSUPPORTED_CALENDAR_POLICY)
    cfg = _base_ortho_config(n=3, staff_count=5, leave_days=0, closed_weekdays=[0, 3, 6])
    t0 = time.monotonic()
    rejected = False
    code = ""
    try:
        solve_full_month(cfg, seed=0, total_budget_seconds=10.0)
    except (ValidationError, ValueError) as exc:
        rejected = True
        code = str(exc)[:60]
    matrix_records.append(
        {
            "case_id": "F3c",
            "group": "F",
            "description": "故意不支援:每週固定休診超週末(週三/六/日)",
            "status": "REJECTED" if rejected else "UNEXPECTED_ACCEPT",
            "elapsed_s": round(time.monotonic() - t0, 2),
            "proven_prefix": 0,
            "normal_shortfall": None,
            "final_shortfall": None,
            "total_target": None,
            "backfill_count": 0,
            "late_gap": None,
            "ac_gap": None,
            "early_gap": None,
            "singles_r": None,
            "ratio_r_pct": None,
            "final_hours_range": None,
            "role_closures": 0,
            "independent_violations": 0,
            "diagnostics": [code],
        }
    )
    assert rejected, "F3c must reject regular closures exceeding weekend days"
