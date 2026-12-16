"""Unified pure-backend staffing certification, structure regression, and fuzz test suite.

Implements CPF-REQ-034, CPF-REQ-031-L3, and CPF-REQ-032 in a single deduplicated module
with three pytest markers:
  - staffing_smoke: Fast representative certified checks + contract boundary (PR CI gate)
  - staffing_certified: Full N=2..6 certified guarantee zone (proven_prefix >= 17 & 0/0/0)
    plus structure regressions and observed math/performance boundary zone
  - staffing_fuzz: Deterministic random-leave fuzz testing across 4 certified archetypes

Runs strictly in-memory against solve_full_month + verify_final_snapshot (no DB/HTTP/UI).
Set STAFFING_REPORT_DIR=<dir> to emit Markdown and JSON certification reports.
"""

from __future__ import annotations

from datetime import date
import os
import random
import time
from typing import Any
from uuid import UUID

from pydantic import ValidationError
import pytest

from scheduling.backfill import solve_full_month
from scheduling.contracts import Configuration
from tests.staffing_matrix_helpers import (
    SHIFT_A,
    SHIFT_B,
    SHIFT_C,
    add_peds_role_and_fixed,
    base_ortho_config,
    build_clinic_profile_config,
    build_n2_buffered_config,
    build_shared_dual_config,
    build_three_role_uneven_config,
    build_two_shift_config,
    clinic_december_2026_real_requests,
    month_open_dates,
    spread_full_off_requests,
    verify_feasible_result,
    write_certification_markdown,
    write_json_report,
)

CERTIFIED_PROVEN_FLOOR = 17
CERTIFIED_BUDGET = float(os.environ.get("STAFFING_CERTIFIED_BUDGET", "60.0"))
STRUCTURE_BUDGET = float(os.environ.get("STAFFING_STRUCTURE_BUDGET", "20.0"))
OBSERVED_BUDGET = float(os.environ.get("STAFFING_OBSERVED_BUDGET", "25.0"))
FUZZ_SAMPLES_PER_ARCHETYPE = int(os.environ.get("FUZZ_SAMPLES_PER_ARCHETYPE", "8"))


# ---------------------------------------------------------------------------
# Module-scoped report accumulators (env-gated: never dirty git by default)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def cert_records():
    records: list[dict[str, Any]] = []
    yield records
    if records:
        write_json_report("certification-report.json", records)
        write_certification_markdown(
            "certification-report.md",
            records,
            title="後端跨規模人力認證與邊界實測報告",
        )


@pytest.fixture(scope="module")
def fuzz_records():
    records: list[dict[str, Any]] = []
    yield records
    if records:
        def _summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
            feas = [r for r in rows if r["status"] in ("OPTIMAL", "FEASIBLE")]
            infeas = [r for r in rows if r["status"] not in ("OPTIMAL", "FEASIBLE")]
            p17 = sum(1 for r in feas if r["proven_prefix"] >= CERTIFIED_PROVEN_FLOOR)
            zero_dev = sum(
                1 for r in feas if (r["late_deficit"], r["ac_deviation"], r["early_deficit"]) == (0, 0, 0)
            )
            return {
                "total": len(rows),
                "feasible": len(feas),
                "infeasible": len(infeas),
                "proven_ge_17": p17,
                "proven_ge_17_pct": round(p17 / len(feas) * 100.0, 1) if feas else 0.0,
                "zero_weekly_deviation": zero_dev,
                "zero_weekly_deviation_pct": round(zero_dev / len(feas) * 100.0, 1) if feas else 0.0,
            }

        zones = sorted({r["zone"] for r in records})
        summary = {
            **_summarize(records),
            "by_archetype": {z: _summarize([r for r in records if r["zone"] == z]) for z in zones},
            "records": records,
        }
        write_json_report("fuzz-report.json", summary)
        write_certification_markdown(
            "fuzz-report.md",
            records,
            title="後端隨機休假模糊壓測報告（staffing_fuzz）",
        )


def _execute_and_record(
    records: list[dict[str, Any]] | None,
    *,
    case_id: str,
    zone: str,
    description: str,
    cfg: dict[str, Any],
    seed: int = 7,
    budget_seconds: float = CERTIFIED_BUDGET,
    stop_after_layer: int | None = CERTIFIED_PROVEN_FLOOR,
    require_certified_targets: bool = False,
    require_proven_floor: int | None = None,
    note: str = "",
):
    t0 = time.monotonic()
    res = solve_full_month(
        cfg,
        seed=seed,
        total_budget_seconds=budget_seconds,
        stop_after_layer=stop_after_layer,
    )
    elapsed = round(time.monotonic() - t0, 2)
    metrics = verify_feasible_result(res, case_id)

    rec: dict[str, Any] = {
        "case_id": case_id,
        "zone": zone,
        "description": description,
        "status": res.status,
        "elapsed_s": elapsed,
        "budget_s": budget_seconds,
        "stop_after_layer": stop_after_layer,
        "diagnostics": sorted({d.code for d in res.diagnostics}),
        "note": note,
        **metrics,
    }
    if records is not None:
        records.append(rec)

    if require_proven_floor is not None:
        assert metrics["proven_prefix"] >= require_proven_floor, (
            f"{case_id} proven_prefix={metrics['proven_prefix']} < {require_proven_floor} "
            f"(stopped at {metrics['next_unproven_layer']} in {elapsed}s)"
        )
    if require_certified_targets:
        assert metrics["late_deficit"] == 0, f"{case_id} late_deficit={metrics['late_deficit']} != 0"
        assert metrics["ac_deviation"] == 0, f"{case_id} two-sided ac_deviation={metrics['ac_deviation']} != 0"
        assert metrics["early_deficit"] == 0, f"{case_id} early_deficit={metrics['early_deficit']} != 0"
    return res, metrics


# ===========================================================================
# TIER 1: staffing_smoke (PR CI fast gate)
# ===========================================================================


@pytest.mark.staffing_smoke
@pytest.mark.parametrize(
    ("case_id", "description", "builder_kind"),
    [
        ("SMK-N3-4", "Smoke: N=3/4人(常態休假)", "n3_4"),
        ("SMK-N3-5-PEDS", "Smoke: N=3/5人+兒童4固定班", "n3_5_peds"),
        ("SMK-N4-6", "Smoke: N=4/6人(常態休假)", "n4_6"),
        ("SMK-N5-7", "Smoke: N=5/7人(常態休假)", "n5_7"),
    ],
    ids=["SMK-N3-4", "SMK-N3-5-PEDS", "SMK-N4-6", "SMK-N5-7"],
)
def test_smoke_certified_representatives(case_id: str, description: str, builder_kind: str) -> None:
    if builder_kind == "n3_4":
        cfg = base_ortho_config(n=3, staff_count=4, leave_days=2, leave_seed=7)
    elif builder_kind == "n3_5_peds":
        cfg = base_ortho_config(n=3, staff_count=5, leave_days=2, leave_seed=7)
        add_peds_role_and_fixed(cfg, qualified_indices=(1, 2), allow_substitution=True)
    elif builder_kind == "n4_6":
        cfg = base_ortho_config(n=4, staff_count=6, leave_days=2, leave_seed=7)
    else:
        cfg = base_ortho_config(n=5, staff_count=7, leave_days=2, leave_seed=7)

    _execute_and_record(
        None,
        case_id=case_id,
        zone="SMOKE_CERTIFIED",
        description=description,
        cfg=cfg,
        seed=7,
        budget_seconds=60.0 if builder_kind == "n5_7" else 45.0,
        stop_after_layer=CERTIFIED_PROVEN_FLOOR,
        require_certified_targets=True,
        require_proven_floor=CERTIFIED_PROVEN_FLOOR,
    )


@pytest.mark.staffing_smoke
def test_smoke_uneven_shift_minutes_rejected_by_contract() -> None:
    """FUT-009: v1 contract fixes all shifts to 240 minutes and rejects uneven lengths."""
    cfg = base_ortho_config(n=3, staff_count=5, leave_days=3, leave_seed=7, paid_minutes=(210, 240, 270))
    with pytest.raises(ValidationError):
        Configuration.model_validate(cfg)


# ===========================================================================
# TIER 2A: staffing_certified — 對外保證認證區 (hard: proven >= 17 & 0/0/0)
# ===========================================================================


@pytest.mark.staffing_certified
@pytest.mark.parametrize(
    ("case_id", "description", "n", "staff", "peds"),
    [
        ("CERT-N3-4", "N=3 / 4人(常態休假)", 3, 4, False),
        ("CERT-N3-5", "N=3 / 5人(常態休假)", 3, 5, False),
        ("CERT-N3-5-PEDS", "N=3 / 5人+兒童4固定班(常態休假)", 3, 5, True),
        ("CERT-N4-6", "N=4 / 6人(常態休假)", 4, 6, False),
        ("CERT-N5-7", "N=5 / 7人(常態休假)", 5, 7, False),
    ],
    ids=["CERT-N3-4", "CERT-N3-5", "CERT-N3-5-PEDS", "CERT-N4-6", "CERT-N5-7"],
)
def test_certified_core_scales(
    cert_records,
    case_id: str,
    description: str,
    n: int,
    staff: int,
    peds: bool,
) -> None:
    cfg = base_ortho_config(n=n, staff_count=staff, leave_days=2, leave_seed=7)
    if peds:
        add_peds_role_and_fixed(cfg, qualified_indices=(1, 2), allow_substitution=True)
    budget = max(CERTIFIED_BUDGET, 90.0) if n >= 5 else CERTIFIED_BUDGET
    _execute_and_record(
        cert_records,
        case_id=case_id,
        zone="CERTIFIED",
        description=description,
        cfg=cfg,
        seed=7,
        budget_seconds=budget,
        stop_after_layer=CERTIFIED_PROVEN_FLOOR,
        require_certified_targets=True,
        require_proven_floor=CERTIFIED_PROVEN_FLOOR,
        note="對外保證達標區：L01–L17 已證最優且 0/0/0",
    )


@pytest.mark.staffing_certified
def test_certified_clinic_2026_12_real_profile(cert_records) -> None:
    """Real 2026-12 clinic profile (docs/clinic-profile.md): proves 0/0/0 targets and L01–L16 optimal."""
    cfg = build_clinic_profile_config(month="2026-12", closed_dates=[], use_real_requests=True)
    _execute_and_record(
        cert_records,
        case_id="CERT-CLINIC-2026-12",
        zone="CERTIFIED",
        description="現行診所 2026-12 實際參數(docs/clinic-profile.md)",
        cfg=cfg,
        seed=7,
        budget_seconds=CERTIFIED_BUDGET,
        stop_after_layer=16,
        require_certified_targets=True,
        require_proven_floor=16,
        note="docs/clinic-profile.md 實際密集半日休：達 0/0/0 且 L01–L16 已證最優",
    )


@pytest.mark.staffing_certified
def test_certified_uneven_leave_capacities(cert_records) -> None:
    cfg = base_ortho_config(n=3, staff_count=5, leave_days=0)
    open_dates = month_open_dates("2026-12", {0})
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
    res, _ = _execute_and_record(
        cert_records,
        case_id="CERT-LEAVE-UNEVEN",
        zone="CERTIFIED",
        description="高度不均排休(0/5/7/9/12天, 5種異質容量)",
        cfg=cfg,
        seed=7,
        budget_seconds=CERTIFIED_BUDGET,
        stop_after_layer=CERTIFIED_PROVEN_FLOOR,
        require_certified_targets=True,
        require_proven_floor=CERTIFIED_PROVEN_FLOOR,
        note="驗證 CPF-REQ-033 異質容量快速通過 L04 並達 17 層",
    )
    assert len(set(res.normal_snapshot.metrics.capacities)) == 5


@pytest.mark.staffing_certified
def test_certified_heavy_partial_off(cert_records) -> None:
    """Heavy partial-off (each staff 5 days mixing A/B/C across 5 weeks, <=1 B-off/week) on N=3/4."""
    cfg = base_ortho_config(n=3, staff_count=4, leave_days=0)
    weekdays = [d for d in month_open_dates("2026-12", {0}) if date.fromisoformat(d).weekday() < 5]
    # Group weekdays into the 5 distinct weeks of 2026-12 so each staff gets 1 partial-off per week
    weeks_map: dict[tuple[int, int], list[str]] = {}
    for ds in weekdays:
        iso = date.fromisoformat(ds).isocalendar()
        weeks_map.setdefault((iso.year, iso.week), []).append(ds)
    week_lists = [weeks_map[k] for k in sorted(weeks_map)]
    shifts_cycle = [SHIFT_A, SHIFT_B, SHIFT_C]
    reqs = []
    for i in range(4):
        days = []
        for wk_idx, w_days in enumerate(week_lists):
            ds = w_days[(i + wk_idx) % len(w_days)]
            days.append({"date": ds, "kind": "PARTIAL_OFF", "offShiftIds": [shifts_cycle[(i + wk_idx) % 3]]})
        reqs.append({"staffId": cfg["staff"][i]["staffId"], "submissionState": "SUBMITTED", "days": days})
    cfg["requests"] = reqs
    _execute_and_record(
        cert_records,
        case_id="CERT-LEAVE-PARTIAL",
        zone="CERTIFIED",
        description="大量半日休(N=3/4人, 每人5天跨5週混A/B/C)",
        cfg=cfg,
        seed=7,
        budget_seconds=CERTIFIED_BUDGET,
        stop_after_layer=CERTIFIED_PROVEN_FLOOR,
        require_certified_targets=True,
        require_proven_floor=CERTIFIED_PROVEN_FLOOR,
    )


@pytest.mark.staffing_certified
def test_certified_concentrated_overlap_leave(cert_records) -> None:
    cfg = base_ortho_config(n=3, staff_count=5, leave_days=0)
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
    _execute_and_record(
        cert_records,
        case_id="CERT-LEAVE-OVERLAP",
        zone="CERTIFIED",
        description="集中撞期排休(第2週3人重疊)",
        cfg=cfg,
        seed=7,
        budget_seconds=CERTIFIED_BUDGET,
        stop_after_layer=CERTIFIED_PROVEN_FLOOR,
        require_certified_targets=True,
        require_proven_floor=CERTIFIED_PROVEN_FLOOR,
    )


@pytest.mark.staffing_certified
def test_certified_mixed_submission_states(cert_records) -> None:
    cfg = base_ortho_config(n=3, staff_count=5, leave_days=3, leave_seed=7)
    for i in (3, 4):
        cfg["requests"][i] = {
            "staffId": cfg["staff"][i]["staffId"],
            "submissionState": "NOT_SUBMITTED",
            "days": [],
        }
    res, _ = _execute_and_record(
        cert_records,
        case_id="CERT-LEAVE-MIXED",
        zone="CERTIFIED",
        description="混用SUBMITTED(3)與NOT_SUBMITTED(2)",
        cfg=cfg,
        seed=7,
        budget_seconds=CERTIFIED_BUDGET,
        stop_after_layer=CERTIFIED_PROVEN_FLOOR,
        require_certified_targets=True,
        require_proven_floor=CERTIFIED_PROVEN_FLOOR,
    )
    for i in (3, 4):
        sid = UUID(cfg["staff"][i]["staffId"])
        assert len(res.month_input.rest_plans[sid].rest_dates) > 0


@pytest.mark.staffing_certified
def test_certified_single_special_closure(cert_records) -> None:
    cfg = base_ortho_config(n=3, staff_count=5, leave_days=0, closed_dates=["2026-12-25"])
    cfg["requests"] = spread_full_off_requests(
        cfg, month="2026-12", leave_days=2, max_same_day=2, seed=7, closed_dates={"2026-12-25"}
    )
    res, _ = _execute_and_record(
        cert_records,
        case_id="CERT-CLOSURE-1D",
        zone="CERTIFIED",
        description="單日特殊休診(12/25)",
        cfg=cfg,
        seed=7,
        budget_seconds=CERTIFIED_BUDGET,
        stop_after_layer=CERTIFIED_PROVEN_FLOOR,
        require_certified_targets=True,
        require_proven_floor=CERTIFIED_PROVEN_FLOOR,
    )
    assert all(a.date != date(2026, 12, 25) for a in res.final_snapshot.assignments)


@pytest.mark.staffing_certified
def test_certified_three_day_special_closure(cert_records) -> None:
    closed = ["2026-12-23", "2026-12-24", "2026-12-25"]
    cfg = base_ortho_config(n=3, staff_count=5, leave_days=2, leave_seed=7, closed_dates=closed)
    res, _ = _execute_and_record(
        cert_records,
        case_id="CERT-CLOSURE-3D",
        zone="CERTIFIED",
        description="連假3日特殊休診(12/23-25)",
        cfg=cfg,
        seed=7,
        budget_seconds=CERTIFIED_BUDGET,
        stop_after_layer=CERTIFIED_PROVEN_FLOOR,
        require_certified_targets=True,
        require_proven_floor=CERTIFIED_PROVEN_FLOOR,
    )
    closed_objs = {date.fromisoformat(ds) for ds in closed}
    assert all(a.date not in closed_objs for a in res.final_snapshot.assignments)


@pytest.mark.staffing_certified
@pytest.mark.parametrize(("case_id", "month"), [("CERT-MONTH-28D", "2026-02"), ("CERT-MONTH-30D", "2026-11")])
def test_certified_different_month_lengths(cert_records, case_id: str, month: str) -> None:
    """28-day & 30-day boundary months with full 4-day allowance spread (max 2 off/day, 0 random pre-rest clash)."""
    cfg = base_ortho_config(month=month, n=3, staff_count=5, leave_days=0)
    cfg["requests"] = spread_full_off_requests(cfg, month=month, leave_days=4, max_same_day=2, seed=11)
    res, _ = _execute_and_record(
        cert_records,
        case_id=case_id,
        zone="CERTIFIED",
        description=f"跨月邊界測試({month}, 排滿4日休且同日最多2人)",
        cfg=cfg,
        seed=7,
        budget_seconds=CERTIFIED_BUDGET,
        stop_after_layer=CERTIFIED_PROVEN_FLOOR,
        require_certified_targets=True,
        require_proven_floor=CERTIFIED_PROVEN_FLOOR,
    )
    year, mon = map(int, month.split("-"))
    assert all(a.date.year == year and a.date.month == mon for a in res.final_snapshot.assignments)


# ===========================================================================
# TIER 2B: staffing_certified — 特殊結構與政策對照 (CPF-REQ-032 獨有覆蓋)
# ===========================================================================


@pytest.mark.staffing_certified
def test_structure_substitution_disabled_triggers_role_closure(cert_records) -> None:
    cfg = base_ortho_config(n=3, staff_count=5, leave_days=0)
    add_peds_role_and_fixed(cfg, qualified_indices=(1, 2), allow_substitution=False)
    cfg["requests"][1]["days"] = [{"date": "2026-12-07", "kind": "FULL_OFF", "offShiftIds": []}]
    cfg["requests"][2]["days"] = [{"date": "2026-12-07", "kind": "FULL_OFF", "offShiftIds": []}]
    res, _ = _execute_and_record(
        cert_records,
        case_id="STRUCT-ROLE-CLOSURE",
        zone="STRUCTURE",
        description="固定班代理人同日全休(不代班→職務停開)",
        cfg=cfg,
        seed=7,
        budget_seconds=STRUCTURE_BUDGET,
        stop_after_layer=CERTIFIED_PROVEN_FLOOR,
        require_proven_floor=CERTIFIED_PROVEN_FLOOR,
        note="驗證 allowSubstitution=False 觸發職務停開與雙階段合規",
    )
    assert len(res.normal_snapshot.role_closures) >= 1


@pytest.mark.staffing_certified
def test_structure_shared_counting_mode(cert_records) -> None:
    cfg = build_shared_dual_config(n=3, staff_count=5, leave_days=3, leave_seed=7)
    _execute_and_record(
        cert_records,
        case_id="STRUCT-SHARED",
        zone="STRUCTURE",
        description="SHARED共享計數模式(2職務共用需求)",
        cfg=cfg,
        seed=7,
        budget_seconds=STRUCTURE_BUDGET,
        stop_after_layer=CERTIFIED_PROVEN_FLOOR,
        note="驗證共用計數雙階段合規與公平重算",
    )


@pytest.mark.staffing_certified
def test_structure_three_roles_uneven_qualifications(cert_records) -> None:
    cfg = build_three_role_uneven_config("2026-12")
    _execute_and_record(
        cert_records,
        case_id="STRUCT-3ROLES",
        zone="STRUCTURE",
        description="3職務資格不均(6人:2全職能/2雙職/2單職)",
        cfg=cfg,
        seed=7,
        budget_seconds=STRUCTURE_BUDGET,
        stop_after_layer=CERTIFIED_PROVEN_FLOOR,
        note="驗證跨職務資格與每日班數上限",
    )


@pytest.mark.staffing_certified
def test_structure_weekend_both_closed_zero_pre_rest(cert_records) -> None:
    cfg = base_ortho_config(n=3, staff_count=5, leave_days=2, leave_seed=7, closed_weekdays=[0, 6])
    res, _ = _execute_and_record(
        cert_records,
        case_id="STRUCT-WKND-CLOSED",
        zone="STRUCTURE",
        description="週六日皆固定休診(零預排休額度)",
        cfg=cfg,
        seed=7,
        budget_seconds=STRUCTURE_BUDGET,
        stop_after_layer=CERTIFIED_PROVEN_FLOOR,
        note="零自由排休額度，不應產生預排休與回補",
    )
    assert all(len(plan.rest_dates) == 0 for plan in res.month_input.rest_plans.values())
    assert len(res.final_snapshot.backfill_assignments) == 0


@pytest.mark.staffing_certified
@pytest.mark.parametrize(
    ("case_id", "description", "kwargs"),
    [
        (
            "STRUCT-POL-LATE",
            "偏晚合理週目標(AC=2/其他晚=2/早=1)",
            {"ac_target": 2, "other_late_target": 2, "early_target": 1},
        ),
        (
            "STRUCT-POL-RELAX",
            "放寬週目標(AC=1/其他晚=1/早=1)",
            {"ac_target": 1, "other_late_target": 1, "early_target": 1},
        ),
        (
            "STRUCT-POL-SAT",
            "週目標適用星期含週六([1..6])",
            {"applicable_weekdays": [1, 2, 3, 4, 5, 6]},
        ),
    ],
    ids=["STRUCT-POL-LATE", "STRUCT-POL-RELAX", "STRUCT-POL-SAT"],
)
def test_structure_policy_variations(cert_records, case_id: str, description: str, kwargs: dict[str, Any]) -> None:
    cfg = base_ortho_config(n=3, staff_count=5, leave_days=3, leave_seed=7, **kwargs)
    _execute_and_record(
        cert_records,
        case_id=case_id,
        zone="STRUCTURE",
        description=description,
        cfg=cfg,
        seed=7,
        budget_seconds=STRUCTURE_BUDGET,
        stop_after_layer=CERTIFIED_PROVEN_FLOOR,
        note="非預設週目標政策對照",
    )


@pytest.mark.staffing_certified
def test_structure_two_shift_clinic(cert_records) -> None:
    cfg = build_two_shift_config("2026-12")
    _execute_and_record(
        cert_records,
        case_id="STRUCT-TWOSHIFT",
        zone="STRUCTURE",
        description="兩班制診所(僅早A/晚C)",
        cfg=cfg,
        seed=7,
        budget_seconds=STRUCTURE_BUDGET,
        stop_after_layer=CERTIFIED_PROVEN_FLOOR,
        note="僅早晚兩班結構驗證",
    )


# ===========================================================================
# TIER 2C: staffing_certified — 已知數學／效能限制區 (100% 合規 + 誠實記錄)
# ===========================================================================


@pytest.mark.staffing_certified
@pytest.mark.parametrize(
    ("case_id", "description", "n", "staff", "leave_days", "buffered_n2", "note"),
    [
        (
            "OBS-N2-3-BUF",
            "N=2 / 3人(每週>=2平日休假緩衝)",
            2,
            3,
            0,
            True,
            "數學下限：C=2必強制AC>=1，9晚需>=4天C=2故必>=4 AC > 3",
        ),
        (
            "OBS-N2-3-FULL",
            "N=2 / 3人(常態休假, 含全勤週)",
            2,
            3,
            2,
            False,
            "數學下限：全勤週每日被迫1 AC，5 AC分給3人必有偏差",
        ),
        (
            "OBS-N4-7",
            "N=4 / 7人(供給約104%)",
            4,
            7,
            2,
            False,
            "數學下限：平日C班20格 < 7×3=21晚，全勤週必缺晚班",
        ),
        (
            "OBS-N5-8",
            "N=5 / 8人(供給約95%)",
            5,
            8,
            2,
            False,
            "大場與高被迫AC(S-N=3)：現行求解器瓶頸於L09",
        ),
        (
            "OBS-N6-9",
            "N=6 / 9人(供給約89%)",
            6,
            9,
            2,
            False,
            "大場9人吃緊：現行求解器瓶頸於L09/L13",
        ),
        (
            "OBS-N6-10",
            "N=6 / 10人(供給約100%)",
            6,
            10,
            2,
            False,
            "極吃緊(平日18格/晚班30=30零餘裕)：瓶頸於L12/L13",
        ),
        (
            "OBS-N3-3-TIGHT",
            "N=3 / 3人(超緊人力, 供給約60%)",
            3,
            3,
            2,
            False,
            "人力不足下限：100%合法但大量缺班需兼職補",
        ),
    ],
    ids=["OBS-N2-3-BUF", "OBS-N2-3-FULL", "OBS-N4-7", "OBS-N5-8", "OBS-N6-9", "OBS-N6-10", "OBS-N3-3-TIGHT"],
)
def test_observed_math_or_solver_boundary_scales(
    cert_records,
    case_id: str,
    description: str,
    n: int,
    staff: int,
    leave_days: int,
    buffered_n2: bool,
    note: str,
) -> None:
    cfg = build_n2_buffered_config("2026-12") if buffered_n2 else base_ortho_config(
        n=n, staff_count=staff, leave_days=leave_days, leave_seed=7
    )
    _execute_and_record(
        cert_records,
        case_id=case_id,
        zone="OBSERVED_LIMIT",
        description=description,
        cfg=cfg,
        seed=7,
        budget_seconds=OBSERVED_BUDGET,
        stop_after_layer=None,
        require_certified_targets=False,
        require_proven_floor=None,
        note=note,
    )


@pytest.mark.staffing_certified
def test_observed_composite_large_clinic(cert_records) -> None:
    cfg = base_ortho_config(n=6, staff_count=10, leave_days=0, closed_dates=["2026-12-25"])
    add_peds_role_and_fixed(cfg, qualified_indices=(1, 2, 3), allow_substitution=True)
    open_dates = month_open_dates("2026-12", {0}, {"2026-12-25"})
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
    _execute_and_record(
        cert_records,
        case_id="OBS-N6-10-COMP",
        zone="OBSERVED_LIMIT",
        description="複合大場(N=6/10人+雙職務+不均休+特殊休診)",
        cfg=cfg,
        seed=7,
        budget_seconds=max(OBSERVED_BUDGET, 45.0),
        stop_after_layer=None,
        note="大場複合壓力測試：驗證100%雙階段合規",
    )


@pytest.mark.staffing_certified
def test_observed_l18_convergence_probe(cert_records) -> None:
    """Track whether L18 (other_weekly_dispersion_sum) / L19 closes without stop_after_layer."""
    cfg = base_ortho_config(n=3, staff_count=5, leave_days=2, leave_seed=7)
    add_peds_role_and_fixed(cfg, qualified_indices=(1, 2), allow_substitution=True)
    _execute_and_record(
        cert_records,
        case_id="OBS-L18-PROBE",
        zone="OBSERVED_LIMIT",
        description="L18–L19 收斂探測(N=3/5人+兒童, 無層數上限)",
        cfg=cfg,
        seed=7,
        budget_seconds=OBSERVED_BUDGET,
        stop_after_layer=None,
        require_certified_targets=True,
        require_proven_floor=CERTIFIED_PROVEN_FLOOR,
        note="追蹤 L18 平方離散瓶頸是否突破",
    )


# ===========================================================================
# TIER 3: staffing_fuzz — 5 種認證原型之確定性隨機休假壓測 (CPF-REQ-031-L3)
# ===========================================================================


def _generate_fuzz_cases() -> list[tuple[str, str, int, int, str, int]]:
    # (prefix, archetype_label, n, staff_count, builder_mode, base_seed)
    archetypes = [
        ("S", "N3_4", 3, 4, "ortho", 3000),
        ("O5", "N3_5_ORTHO", 3, 5, "ortho", 3500),
        ("CP", "CLINIC_PROFILE", 3, 5, "clinic_profile", 4000),
        ("L4", "N4_6", 4, 6, "ortho", 5000),
        ("L5", "N5_7", 5, 7, "ortho", 6000),
    ]
    cases: list[tuple[str, str, int, int, str, int]] = []
    for prefix, arch, n, staff, mode, base_seed in archetypes:
        for k in range(FUZZ_SAMPLES_PER_ARCHETYPE):
            cases.append((f"FZ-{prefix}-{k + 1:02d}", arch, n, staff, mode, base_seed + k))
    return cases


FUZZ_CASES = _generate_fuzz_cases()


def _build_fuzz_config(n: int, staff_count: int, mode: str, leave_seed: int) -> dict[str, Any]:
    closed_dates: list[str] = []
    if mode == "clinic_profile":
        # Exact docs/clinic-profile.md parameters; alternate Scenario 1 (no closure) & Scenario 2 (12/25 closure)
        if leave_seed % 2 == 1:
            closed_dates = ["2026-12-25"]
        cfg = build_clinic_profile_config(month="2026-12", closed_dates=closed_dates, use_real_requests=False)
    else:
        cfg = base_ortho_config(month="2026-12", n=n, staff_count=staff_count, leave_days=0)

    open_dates = month_open_dates("2026-12", {0}, set(closed_dates))
    rnd = random.Random(leave_seed)
    reqs: list[dict[str, Any]] = []
    for i in range(staff_count):
        if rnd.random() < 0.10:
            reqs.append({"staffId": cfg["staff"][i]["staffId"], "submissionState": "NOT_SUBMITTED", "days": []})
            continue
        num_days = rnd.randint(0, 6)
        chosen = sorted(rnd.sample(open_dates, num_days)) if num_days > 0 else []
        days = []
        for ds in chosen:
            wd = date.fromisoformat(ds).weekday()
            if rnd.random() < 0.60:
                days.append({"date": ds, "kind": "FULL_OFF", "offShiftIds": []})
            else:
                shift_pool = [SHIFT_A, SHIFT_B] if wd == 5 else [SHIFT_A, SHIFT_B, SHIFT_C]
                days.append({"date": ds, "kind": "PARTIAL_OFF", "offShiftIds": [rnd.choice(shift_pool)]})
        reqs.append({"staffId": cfg["staff"][i]["staffId"], "submissionState": "SUBMITTED", "days": days})
    cfg["requests"] = reqs
    return cfg


@pytest.mark.staffing_fuzz
@pytest.mark.parametrize(
    ("case_id", "archetype", "n", "staff_count", "mode", "leave_seed"),
    FUZZ_CASES,
    ids=[c[0] for c in FUZZ_CASES],
)
def test_random_leave_fuzz_certified_archetypes(
    fuzz_records,
    case_id: str,
    archetype: str,
    n: int,
    staff_count: int,
    mode: str,
    leave_seed: int,
) -> None:
    cfg = _build_fuzz_config(n, staff_count, mode, leave_seed)
    budget = 45.0 if n >= 4 else 25.0
    t0 = time.monotonic()
    res = solve_full_month(cfg, seed=0, total_budget_seconds=budget, stop_after_layer=CERTIFIED_PROVEN_FLOOR)
    elapsed = round(time.monotonic() - t0, 2)

    closed_tag = "+12/25休診" if cfg["period"]["closedDates"] else ""
    if res.status in ("OPTIMAL", "FEASIBLE"):
        metrics = verify_feasible_result(res, case_id)
        fuzz_records.append(
            {
                "case_id": case_id,
                "zone": f"FUZZ:{archetype}",
                "description": f"{archetype}(N={n}/{staff_count}{closed_tag}, seed={leave_seed})",
                "status": res.status,
                "elapsed_s": elapsed,
                "diagnostics": sorted({d.code for d in res.diagnostics}),
                "note": "0/0/0" if (metrics["late_deficit"], metrics["ac_deviation"], metrics["early_deficit"]) == (0, 0, 0) else "隨機休假偶發偏差",
                **metrics,
            }
        )
    else:
        assert res.normal_snapshot is None and res.final_snapshot is None
        assert res.diagnostics, f"{case_id} infeasible without actionable diagnostics"
        fuzz_records.append(
            {
                "case_id": case_id,
                "zone": f"FUZZ:{archetype}",
                "description": f"{archetype}(N={n}/{staff_count}{closed_tag}, seed={leave_seed})",
                "status": res.status,
                "elapsed_s": elapsed,
                "diagnostics": sorted({d.code for d in res.diagnostics}),
                "note": "偶發隨機休假衝突安全拒絕",
            }
        )
