"""Layer 1 verification: infeasible boundary rejection and actionable diagnostics (CPF-REQ-031-L1).

Covers 7 typical infeasible clinic configurations ensuring safe rejection and
structured diagnostics within tight time bounds. Writes layer1-report.json only
when STAFFING_REPORT_DIR is set.
"""

from __future__ import annotations

import time
from typing import Any

from pydantic import ValidationError
import pytest

from scheduling.backfill import solve_full_month
from scheduling.contracts import Configuration
from tests.staffing_matrix_helpers import (
    ROLE_ORTHO,
    ROLE_PEDS,
    SHIFT_A,
    SHIFT_B,
    SHIFT_C,
    add_peds_role_and_fixed as _add_peds_role_and_fixed,
    base_ortho_config as _base_ortho_config,
    write_json_report,
)

pytestmark = pytest.mark.staffing_smoke


@pytest.fixture(scope="module")
def l1_records():
    records: list[dict[str, Any]] = []
    yield records
    write_json_report("layer1-report.json", records)


def _record(
    records: list[dict[str, Any]],
    *,
    case_id: str,
    description: str,
    expected_code: str,
    status: str,
    elapsed_s: float,
    max_seconds: float,
    matched_codes: list[str],
    has_date: bool,
    passed: bool,
) -> None:
    records.append(
        {
            "case_id": case_id,
            "description": description,
            "expected_code": expected_code,
            "status": status,
            "elapsed_s": round(elapsed_s, 3),
            "max_seconds": max_seconds,
            "actual_codes": matched_codes,
            "has_date": has_date,
            "passed": passed,
        }
    )


@pytest.mark.parametrize(("case_id", "n", "staff"), [("L1-01a", 2, 4), ("L1-01b", 3, 6)])
@pytest.mark.parametrize("ac_priority", [False, True])
def test_l1_01_saturday_overstaffed(ac_priority, l1_records, case_id, n, staff):
    if ac_priority:
        l1_records = []  # Keep the legacy certification report one row per case.
    cfg = _base_ortho_config(n=n, staff_count=staff, leave_days=0)
    t0 = time.monotonic()
    res = solve_full_month(cfg, ac_priority=ac_priority, seed=0, total_budget_seconds=10.0)
    dt = time.monotonic() - t0
    codes = [d.code for d in res.diagnostics]
    has_date = any(d.code == "DAILY_CAPACITY_EXCEEDED_BY_STAFF" and d.date is not None for d in res.diagnostics)
    ok = (
        res.status in ("INFEASIBLE", "NO_SOLUTION_FOUND")
        and res.normal_snapshot is None
        and "DAILY_CAPACITY_EXCEEDED_BY_STAFF" in codes
        and has_date
        and dt < 5.0
    )
    _record(
        l1_records,
        case_id=case_id,
        description=f"週六人數超名額(N={n}/{staff}人)",
        expected_code="DAILY_CAPACITY_EXCEEDED_BY_STAFF",
        status=res.status,
        elapsed_s=dt,
        max_seconds=5.0,
        matched_codes=sorted(set(codes)),
        has_date=has_date,
        passed=ok,
    )
    assert ok, f"{case_id} failed: status={res.status} dt={dt:.2f}s codes={codes}"


@pytest.mark.parametrize("ac_priority", [False, True])
def test_l1_02_low_staff_leave_overlap_shortage(ac_priority, l1_records):
    if ac_priority:
        l1_records = []  # Keep the legacy certification report one row per case.
    cfg = _base_ortho_config(n=2, staff_count=3, leave_days=0)
    # 2 of 3 staff take full leave on 2026-12-08 (Tue) -> 1 left, max 2 shifts < 3 minimumFullTime
    cfg["requests"][0]["days"] = [{"date": "2026-12-08", "kind": "FULL_OFF", "offShiftIds": []}]
    cfg["requests"][1]["days"] = [{"date": "2026-12-08", "kind": "FULL_OFF", "offShiftIds": []}]
    t0 = time.monotonic()
    res = solve_full_month(cfg, ac_priority=ac_priority, seed=0, total_budget_seconds=10.0)
    dt = time.monotonic() - t0
    codes = [d.code for d in res.diagnostics]
    has_date = any(
        d.code == "DAILY_STAFF_SHORTAGE_FOR_MINIMUM" and str(d.date) == "2026-12-08" for d in res.diagnostics
    )
    ok = (
        res.status in ("INFEASIBLE", "NO_SOLUTION_FOUND")
        and res.normal_snapshot is None
        and "DAILY_STAFF_SHORTAGE_FOR_MINIMUM" in codes
        and has_date
        and dt < 2.0
    )
    _record(
        l1_records,
        case_id="L1-02",
        description="少人力休假撞期(N=2/3人同日2人全休)",
        expected_code="DAILY_STAFF_SHORTAGE_FOR_MINIMUM",
        status=res.status,
        elapsed_s=dt,
        max_seconds=2.0,
        matched_codes=sorted(set(codes)),
        has_date=has_date,
        passed=ok,
    )
    assert ok, f"L1-02 failed: status={res.status} dt={dt:.2f}s codes={codes}"


@pytest.mark.parametrize("ac_priority", [False, True])
def test_l1_03_daily_distinct_minimum_shortage(ac_priority, l1_records):
    if ac_priority:
        l1_records = []  # Keep the legacy certification report one row per case.
    cfg = _base_ortho_config(n=3, staff_count=4, leave_days=0)
    # 3 of 4 staff take full leave on 2026-12-10 -> only 1 distinct ortho staff < dailyDistinctMinimums=2
    for i in (0, 1, 2):
        cfg["requests"][i]["days"] = [{"date": "2026-12-10", "kind": "FULL_OFF", "offShiftIds": []}]
    t0 = time.monotonic()
    res = solve_full_month(cfg, ac_priority=ac_priority, seed=0, total_budget_seconds=10.0)
    dt = time.monotonic() - t0
    codes = [d.code for d in res.diagnostics]
    has_distinct = any(
        d.code == "DAILY_STAFF_SHORTAGE_FOR_MINIMUM"
        and str(d.date) == "2026-12-10"
        and d.details.get("shortageKind") == "DAILY_DISTINCT_STAFF"
        for d in res.diagnostics
    )
    ok = (
        res.status in ("INFEASIBLE", "NO_SOLUTION_FOUND")
        and res.normal_snapshot is None
        and has_distinct
        and dt < 2.0
    )
    _record(
        l1_records,
        case_id="L1-03",
        description="平日不同正職最低人數不足(4人中3人同日休)",
        expected_code="DAILY_STAFF_SHORTAGE_FOR_MINIMUM",
        status=res.status,
        elapsed_s=dt,
        max_seconds=2.0,
        matched_codes=sorted(set(codes)),
        has_date=has_distinct,
        passed=ok,
    )
    assert ok, f"L1-03 failed: status={res.status} dt={dt:.2f}s diags={res.diagnostics}"


def test_l1_04_no_legal_substitute(l1_records):
    cfg = _base_ortho_config(n=3, staff_count=5, leave_days=0)
    _add_peds_role_and_fixed(cfg, qualified_indices=(1, 2), allow_substitution=True)
    cfg["requests"][1]["days"] = [{"date": "2026-12-07", "kind": "FULL_OFF", "offShiftIds": []}]
    cfg["requests"][2]["days"] = [{"date": "2026-12-07", "kind": "FULL_OFF", "offShiftIds": []}]
    t0 = time.monotonic()
    res = solve_full_month(cfg, seed=0, total_budget_seconds=10.0)
    dt = time.monotonic() - t0
    codes = [d.code for d in res.diagnostics]
    has_date = any(d.code == "NO_LEGAL_SUBSTITUTE" and str(d.date) == "2026-12-07" for d in res.diagnostics)
    ok = res.status == "INFEASIBLE" and res.normal_snapshot is None and has_date and dt < 2.0
    _record(
        l1_records,
        case_id="L1-04",
        description="固定班原人與代理人同日全休(允許代班)",
        expected_code="NO_LEGAL_SUBSTITUTE",
        status=res.status,
        elapsed_s=dt,
        max_seconds=2.0,
        matched_codes=sorted(set(codes)),
        has_date=has_date,
        passed=ok,
    )
    assert ok, f"L1-04 failed: status={res.status} dt={dt:.2f}s codes={codes}"


def test_l1_05_required_shift_conflicts_availability(l1_records):
    cfg = _base_ortho_config(n=3, staff_count=5, leave_days=0)
    for entry in cfg["staff"][0]["availableWeekly"]:
        if entry["weekday"] == 1:
            entry["shiftIds"] = [SHIFT_A, SHIFT_B]
    cfg["requests"][0]["days"] = [{"date": "2026-12-07", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_A, SHIFT_B]}]
    t0 = time.monotonic()
    code = ""
    rejected = False
    try:
        Configuration.model_validate(cfg)
        solve_full_month(cfg, seed=0, total_budget_seconds=5.0)
    except (ValidationError, ValueError) as exc:
        rejected = True
        code = type(exc).__name__
    dt = time.monotonic() - t0
    ok = rejected and code == "RequestConflict" and dt < 1.0
    _record(
        l1_records,
        case_id="L1-05",
        description="個人排休推導指定班撞常態不可用(CPF-REQ-002)",
        expected_code="RequestConflict",
        status="REJECTED" if rejected else "UNEXPECTED_ACCEPT",
        elapsed_s=dt,
        max_seconds=1.0,
        matched_codes=[code],
        has_date=True,
        passed=ok,
    )
    assert ok, f"L1-05 failed: rejected={rejected} code={code} dt={dt:.2f}s"


def test_l1_06_unsupported_excess_regular_closures(l1_records):
    cfg = _base_ortho_config(n=3, staff_count=5, leave_days=0, closed_weekdays=[0, 3, 6])
    t0 = time.monotonic()
    code = ""
    rejected = False
    try:
        solve_full_month(cfg, seed=0, total_budget_seconds=5.0)
    except (ValidationError, ValueError) as exc:
        rejected = True
        code = str(exc)
    dt = time.monotonic() - t0
    ok = rejected and "UNSUPPORTED_CALENDAR_POLICY" in code and dt < 1.0
    _record(
        l1_records,
        case_id="L1-06",
        description="每週固定休診超週末(週三/六/日)",
        expected_code="UNSUPPORTED_CALENDAR_POLICY",
        status="REJECTED" if rejected else "UNEXPECTED_ACCEPT",
        elapsed_s=dt,
        max_seconds=1.0,
        matched_codes=[code[:60]],
        has_date=False,
        passed=ok,
    )
    assert ok, f"L1-06 failed: rejected={rejected} code={code} dt={dt:.2f}s"


@pytest.mark.parametrize("ac_priority", [False, True])
def test_l1_07_unqualified_role_minimum_shortage(ac_priority, l1_records):
    if ac_priority:
        l1_records = []  # Keep the legacy certification report one row per case.
    cfg = _base_ortho_config(n=3, staff_count=5, leave_days=0)
    # Add peds role with minimumFullTime=1 on Mon C, but NO staff has ROLE_PEDS qualification
    cfg["roles"].append({"roleId": ROLE_PEDS, "name": "小兒", "weeklyOpen": [{"weekday": 1, "shiftIds": [SHIFT_C]}]})
    cfg["coverage"]["slots"].append(
        {
            "weekday": 1,
            "shiftId": SHIFT_C,
            "roleId": ROLE_PEDS,
            "targetCount": 1,
            "minimumFullTime": 1,
            "maximumCount": 1,
        }
    )
    t0 = time.monotonic()
    res = solve_full_month(cfg, ac_priority=ac_priority, seed=0, total_budget_seconds=10.0)
    dt = time.monotonic() - t0
    codes = [d.code for d in res.diagnostics]
    has_slot = any(
        d.code == "DAILY_STAFF_SHORTAGE_FOR_MINIMUM"
        and d.date is not None
        and d.details.get("shortageKind") == "SLOT_MINIMUM_FT"
        for d in res.diagnostics
    )
    ok = (
        res.status in ("INFEASIBLE", "NO_SOLUTION_FOUND")
        and res.normal_snapshot is None
        and has_slot
        and dt < 2.0
    )
    _record(
        l1_records,
        case_id="L1-07",
        description="職務開放班別要求正職但全院無人具備該資格",
        expected_code="DAILY_STAFF_SHORTAGE_FOR_MINIMUM",
        status=res.status,
        elapsed_s=dt,
        max_seconds=2.0,
        matched_codes=sorted(set(codes)),
        has_date=has_slot,
        passed=ok,
    )
    assert ok, f"L1-07 failed: status={res.status} dt={dt:.2f}s diags={res.diagnostics}"
