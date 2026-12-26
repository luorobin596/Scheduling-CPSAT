"""TDD acceptance tests for 4.2 render-version-reports (T20-21 & T23, UI-REQ-018, API-REQ-003/012)."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from uuid import uuid4

from fastapi.testclient import TestClient
from tests.conftest import authenticated_client

from scheduling.api import create_app
from scheduling.backfill import solve_full_month
from scheduling.contracts import Configuration
from scheduling.repository import Repository
from tests.conftest import uid
from tests.test_browse_version_schedules import _make_schedule_month_config


def _make_152_8_168_synthetic_run() -> dict:
    """Construct a complete persisted Run dict matching UI-AC-018: normal 152h, backfill 8h, capacity 168h."""
    s_a, s_b, s_c = uid(701), uid(702), uid(703)
    r_ortho, r_peds = uid(711), uid(712)
    p1, p2, pt1 = uid(721), uid(722), uid(723)
    run_id = str(uuid4())
    result_id = str(uuid4())
    config_id = str(uuid4())

    weekly_open = [{"weekday": wd, "shiftIds": [s_a, s_b, s_c]} for wd in (1, 2, 3, 4, 5)] + [
        {"weekday": 6, "shiftIds": [s_a, s_b]}
    ]
    config = {
        "schemaVersion": 1,
        "calendar": {"timezone": "Asia/Taipei", "closedWeekdays": [0], "weeklyOpen": weekly_open},
        "shifts": [
            {"shiftId": s_a, "name": "早診", "startTime": "08:00", "endTime": "12:00", "paidMinutes": 240},
            {"shiftId": s_b, "name": "午診", "startTime": "13:30", "endTime": "17:30", "paidMinutes": 240},
            {"shiftId": s_c, "name": "晚診", "startTime": "18:00", "endTime": "22:00", "paidMinutes": 240},
        ],
        "roles": [
            {"roleId": r_ortho, "name": "骨科", "weeklyOpen": deepcopy(weekly_open)},
            {"roleId": r_peds, "name": "小兒", "weeklyOpen": [{"weekday": 1, "shiftIds": [s_c]}]},
        ],
        "coverage": {"countingMode": "INDEPENDENT", "slots": [], "dailyDistinctMinimums": []},
        "staff": [
            {
                "staffId": p1,
                "employeeNumber": 1,
                "name": "林甲<script>alert(1)</script>",
                "employmentType": "FT",
                "roleIds": [r_ortho, r_peds],
                "availableWeekly": deepcopy(weekly_open),
            },
            {
                "staffId": p2,
                "employeeNumber": 2,
                "name": "陳乙",
                "employmentType": "FT",
                "roleIds": [r_ortho],
                "availableWeekly": deepcopy(weekly_open),
            },
            {
                "staffId": pt1,
                "employeeNumber": 3,
                "name": "兼職丙",
                "employmentType": "PT",
                "roleIds": [r_ortho],
                "availableWeekly": [{"weekday": 1, "shiftIds": [s_a]}],
            },
        ],
        "fixedAssignments": [],
        "requests": [
            {
                "staffId": p1,
                "submissionState": "SUBMITTED",
                "days": [
                    # Partial off B & C -> required shift is ONLY A => working A alone is a VOLUNTARY single!
                    {"date": "2026-11-02", "kind": "PARTIAL_OFF", "offShiftIds": [s_b, s_c]},
                ],
            },
            {"staffId": p2, "submissionState": "SUBMITTED", "days": []},
        ],
        "period": {"month": "2026-11", "closedDates": []},
        "mode": "COMFORT",
        "roleBindings": {"extraRoleIds": [r_ortho], "specialPairRoleId": r_ortho},
        "comfortPolicy": {
            "applicableWeekdays": [1, 2, 3, 4, 5],
            "acTarget": 2,
            "otherLateTarget": 1,
            "earlyTarget": 2,
            "patternMapping": {
                "late": [[s_a, s_c], [s_b, s_c], [s_c]],
                "early": [[s_a, s_b], [s_a], [s_b]],
                "combination": [s_a, s_c],
                "other": [[s_b, s_c], [s_a, s_b]],
            },
        },
        "presentation": {
            "sourceColors": {
                "personal": "#cfe2f3",
                "systemRest": "#d9ead3",
                "extra": "#d9ead3",
                "roleClosure": "#f4cccc",
                "clinicClosure": "#d9d9d9",
            },
            # Default black for 骨科; explicit red ONLY for 小兒.
            "roleTextColors": {r_peds: "#cc0000"},
        },
    }

    days = [
        {
            "date": "2026-11-01",
            "weekday": 0,
            "weekIndex": 0,
            "inMonth": True,
            "countsForMonthMetrics": False,
            "specialClosed": False,
            "regularClosed": True,
            "openShifts": [],
            "virtualWeeklyReason": None,
        },
        {
            "date": "2026-11-02",
            "weekday": 1,
            "weekIndex": 0,
            "inMonth": True,
            "countsForMonthMetrics": True,
            "specialClosed": False,
            "regularClosed": False,
            "openShifts": [s_a, s_b, s_c],
            "virtualWeeklyReason": None,
        },
        {
            "date": "2026-11-03",
            "weekday": 2,
            "weekIndex": 0,
            "inMonth": True,
            "countsForMonthMetrics": True,
            "specialClosed": False,
            "regularClosed": False,
            "openShifts": [s_a, s_b, s_c],
            "virtualWeeklyReason": None,
        },
        {
            "date": "2026-11-07",
            "weekday": 6,
            "weekIndex": 0,
            "inMonth": True,
            "countsForMonthMetrics": True,
            "specialClosed": False,
            "regularClosed": False,
            "openShifts": [s_a, s_b],
            "virtualWeeklyReason": None,
        },
    ]
    days.extend([
        {**days[0], "date": "2026-11-08", "weekIndex": 1},
        {**days[-1], "date": "2026-11-14", "weekIndex": 1},
    ])

    normal_traced = [
        # Voluntary single for p1 on 2026-11-02 (PARTIAL_OFF left only A)
        {
            "staffId": p1,
            "date": "2026-11-02",
            "shiftId": s_a,
            "roleId": r_ortho,
            "stage": "NORMAL",
            "source": "PERSONAL_REQUIRED",
            "preRestDate": None,
            "backfillRound": None,
        },
        # Involuntary single for p1 on 2026-11-03 (no partial-off request; only C in 小兒)
        {
            "staffId": p1,
            "date": "2026-11-03",
            "shiftId": s_c,
            "roleId": r_peds,
            "stage": "NORMAL",
            "source": "NORMAL_SYSTEM",
            "preRestDate": None,
            "backfillRound": None,
        },
        # Normal Saturday shift for p2
        {
            "staffId": p2,
            "date": "2026-11-07",
            "shiftId": s_a,
            "roleId": r_ortho,
            "stage": "NORMAL",
            "source": "NORMAL_SYSTEM",
            "preRestDate": None,
            "backfillRound": None,
        },
    ]
    final_traced = [
        *normal_traced,
        # Backfill Saturday A+B (8h = 480 min) on p1's pre-rest Saturday 2026-11-07!
        {
            "staffId": p1,
            "date": "2026-11-07",
            "shiftId": s_a,
            "roleId": r_ortho,
            "stage": "FINAL_EXTRA",
            "source": "EXTRA_BACKFILL",
            "preRestDate": "2026-11-07",
            "backfillRound": 1,
        },
        {
            "staffId": p1,
            "date": "2026-11-07",
            "shiftId": s_b,
            "roleId": r_ortho,
            "stage": "FINAL_EXTRA",
            "source": "EXTRA_BACKFILL",
            "preRestDate": "2026-11-07",
            "backfillRound": 1,
        },
    ]

    normal_snapshot = {
        "normalization": {
            "seed": 7,
            "weekendDayCount": 9,
            "regularClosureDayCount": 5,
            "days": days,
            "restPlans": {},
        },
        "tracedAssignments": normal_traced,
        "weeklyTargets": {
            "weeks": [0, 1],
            "staffIds": [p1, p2],
            "lateTargets": [[3, 3], [2, 3]],
            "acTargets": [[2, 2], [2, 2]],
            "earlyTargets": [[2, 2], [2, 1]],
            "lateOpportunities": [[4, 4], [3, 4]],
            "acOpportunities": [[3, 3], [2, 3]],
            "earlyOpportunities": [[4, 4], [3, 3]],
        },
        "metrics": {
            "staffIds": [p1, p2],
            "singles": [1, 0],
            "hours": [9120, 9600],
            "capacities": [10080, 10080],
            "weeklySingles": [[1, 0], [0, 0]],
            # p1 misses week-1 late (2/3 -> deficit 1) and week-2 ac (1/2 -> deficit 1); p2 meets all!
            "late": [[2, 3], [2, 3]],
            "ac": [[2, 2], [1, 2]],
            "early": [[2, 2], [2, 1]],
            "bc": [[0, 1], [1, 1]],
            "ab": [[2, 2], [2, 1]],
            "lateTargets": [[3, 3], [2, 3]],
            "acTargets": [[2, 2], [2, 2]],
            "earlyTargets": [[2, 2], [2, 1]],
        },
        "objectives": [
            {"layer": i, "name": f"layer_{i}", "numerator": "0", "denominator": "1", "isProvenOptimal": i <= 15}
            for i in range(1, 20)
        ],
        "provenPrefix": 15,
        "saturdayPairCount": 0,
        "saturdayPairProven": False,
        "roleClosures": [],
        "solverInfo": {"status": "FEASIBLE", "stopReason": "TIME_LIMIT", "provenPrefix": 15},
    }

    final_snapshot = {
        "tracedAssignments": final_traced,
        "preRestTraces": [
            {
                "staffId": p1,
                "date": "2026-11-07",
                "status": "FULLY_FILLED",
                "filledShifts": [
                    {"staffId": p1, "date": "2026-11-07", "shiftId": s_a, "roleId": r_ortho},
                    {"staffId": p1, "date": "2026-11-07", "shiftId": s_b, "roleId": r_ortho},
                ],
                "source": "SYSTEM_PRE_REST",
            }
        ],
        "remainingShortfalls": [
            {
                "date": "2026-11-02",
                "weekday": 1,
                "shiftId": s_a,
                "roleId": r_ortho,
                "countingMode": "INDEPENDENT",
                "targetCount": 3,
                "assignedCount": 1,
                "shortfall": 2,
                "closedRoles": [],
            }
        ],
        "staffSummaries": [
            {
                "staffId": p1,
                "capacityMinutes": 10080,  # 168h
                "normalMinutes": 9120,     # 152h
                "backfillMinutes": 480,    # 8h
                "finalMinutes": 9600,      # 160h
                "normalRatio": {"numerator": "19", "denominator": "21"},
                "normalSingles": 1,        # 1 involuntary single in Normal snapshot
                "finalSingles": 1,
                "normalSaturdayShifts": 0,
                "finalSaturdayShifts": 2,  # Backfilled 2 shifts on Saturday -> 1 final pair!
                "normalSaturdayPairs": 0,
                "finalSaturdayPairs": 1,
            },
            {
                "staffId": p2,
                "capacityMinutes": 10080,  # 168h
                "normalMinutes": 9600,     # 160h
                "backfillMinutes": 0,      # 0h -> display "160" without "+ 0"
                "finalMinutes": 9600,
                "normalRatio": {"numerator": "20", "denominator": "21"},
                "normalSingles": 0,
                "finalSingles": 0,
                "normalSaturdayShifts": 1,
                "finalSaturdayShifts": 1,
                "normalSaturdayPairs": 0,
                "finalSaturdayPairs": 0,
            },
        ],
        "finalSaturdayPairCount": 1,
        "solverInfo": {"status": "FEASIBLE", "stopReason": "TIME_LIMIT", "provenPrefix": 15},
    }

    return {
        "runId": run_id,
        "resultId": result_id,
        "configurationId": config_id,
        "month": "2026-11",
        "mode": "COMFORT",
        "seed": 7,
        "budgetMs": 15000,
        "jobState": "COMPLETED",
        "outcome": "SOLVED",
        "hasNormalCheckpoint": True,
        "hasFinalSolution": True,
        "inputHash": "in-hash-1",
        "normalHash": "norm-hash-1",
        "finalHash": "fin-hash-1",
        "finalizedAt": datetime.now(UTC).isoformat(),
        "progress": {"phase": "COMPLETED", "stopReason": "TIME_LIMIT", "provenPrefix": 15},
        "inputSnapshot": {
            "schemaVersion": 1,
            "policyVersion": "comfort-v1",
            "modelVersion": "comfort-cpsat-v1",
            "configurationId": config_id,
            "month": "2026-11",
            "mode": "COMFORT",
            "configuration": config,
            "effectivePolicy": {
                "specialDayPolicy": {"weekday": 6, "roleId": r_ortho},
            },
        },
        "normalSnapshot": normal_snapshot,
        "finalSnapshot": final_snapshot,
        "validation": {"ok": True},
    }


def _publish_solved_run(
    repo: Repository,
    scope: str,
    raw_cfg: dict,
    *,
    base_id: str | None = None,
    seed: int = 7,
) -> tuple[dict, dict]:
    saved = repo.save(scope, Configuration.model_validate(raw_cfg), base_id, f"save-{uuid4()}")
    cfg = Configuration.model_validate(saved["configuration"])
    solved = solve_full_month(cfg, policy=saved["effectivePolicy"], seed=seed, total_budget_seconds=10.0)
    assert solved.status in ("OPTIMAL", "FEASIBLE")
    assert solved.normal_snapshot is not None and solved.final_snapshot is not None
    run = repo.create_run(
        scope,
        configuration_id=saved["configurationId"],
        key=f"run-{uuid4()}",
        seed=seed,
        budget_ms=10_000,
    )
    repo.save_normal_checkpoint(
        scope,
        run["runId"],
        solved.month_input,
        solved.normal_snapshot,
        solver_info={"status": solved.status, "stopReason": solved.stop_reason, "provenPrefix": solved.normal_snapshot.proven_prefix},
    )
    published = repo.publish_final_result(
        scope,
        run["runId"],
        solved.month_input,
        solved.normal_snapshot,
        solved.final_snapshot,
        solver_info={"status": solved.status, "stopReason": solved.stop_reason, "provenPrefix": solved.normal_snapshot.proven_prefix},
    )
    return saved, published


# ---------------------------------------------------------------------------
# Task 1.1: 152 + 8 = 160, 152/168 (90.5%), voluntary/involuntary singles,
#           weekly soft-target deficits, final Saturday distribution, HTML safety
# ---------------------------------------------------------------------------


def test_weekly_report_labels_complete_weeks_and_shades_only_month_boundaries():
    from scheduling.reporting import build_report_data, render_report_html

    run = _make_152_8_168_synthetic_run()
    normal = run["normalSnapshot"]
    days = normal["normalization"]["days"]
    day_template = days[0]
    first_sunday = date(2026, 12, 27)
    days.clear()
    for offset in range(14):
        day = first_sunday + timedelta(days=offset)
        days.append({
            **day_template, "date": day.isoformat(), "weekday": offset % 7,
            "weekIndex": offset // 7, "inMonth": day.month == 1,
        })
    html = render_report_html(build_report_data(run))
    assert '<th scope="col" class="boundary-week">第 1 週（12/27～1/2）</th>' in html
    assert '<th scope="col">第 2 週（1/3～1/9）</th>' in html
    assert html.count('<td class="num boundary-week">') == 2
    assert '淺灰色' in html

    legacy_data = build_report_data(run, template_version="report-1")
    legacy_html = render_report_html(legacy_data)
    assert '第 1 週（晚／AC／早／非自願單）' in legacy_html
    assert 'boundary-week' not in legacy_html


def test_report_3_highlights_over_and_under_target_deviations_and_preserves_legacy():
    from scheduling.reporting import build_report_data, render_report_html

    run = _make_152_8_168_synthetic_run()
    metrics = run["normalSnapshot"]["metrics"]
    # Week 1: p1 has late=4/3 (+1), ac=2/1 (+1), early=1/2 (-1); p2 hits exact targets (3/3, 1/1, 2/2).
    # Week 2: both hit exact targets.
    metrics["late"] = [[4, 3], [3, 3]]
    metrics["lateTargets"] = [[3, 3], [3, 3]]
    metrics["ac"] = [[2, 1], [1, 1]]
    metrics["acTargets"] = [[1, 1], [1, 1]]
    metrics["early"] = [[1, 2], [2, 2]]
    metrics["earlyTargets"] = [[2, 2], [2, 2]]

    data = build_report_data(run)
    assert data["templateVersion"] == "report-3"
    gaps = data["weeklyTargets"]["softTargetGaps"]
    assert {(g["weekNumber"], g["metricKey"], g["target"], g["actual"], g["deficit"], g["excess"], g["delta"]) for g in gaps} == {
        (1, "late", 3, 4, 0, 1, 1),
        (1, "ac", 1, 2, 0, 1, 1),
        (1, "early", 2, 1, 1, 0, -1),
    }

    html = render_report_html(data)
    # Table 3-1 highlights all three != target items in red (4/3, 2/1, 1/2), and NOT exact matches.
    assert '<span class="gap-highlight">4/3</span>' in html
    assert '<span class="gap-highlight">2/1</span>' in html
    assert '<span class="gap-highlight">1/2</span>' in html
    assert '<span class="">3/3</span>' in html
    assert '<span class="">1/1</span>' in html
    assert '<span class="">2/2</span>' in html
    # Table 3-2 displays signed +1 for over-target and -1 for under-target (3 entries total).
    assert "共 3 筆" in html
    assert '<td class="num gap-highlight">+1</td>' in html
    assert '<td class="num gap-highlight">-1</td>' in html
    assert '<p class="ok-banner">所有正職員工' not in html

    # When every cell matches target exactly, zero red highlights and green banner shows.
    metrics["late"] = [[3, 3], [3, 3]]
    metrics["ac"] = [[1, 1], [1, 1]]
    metrics["early"] = [[2, 2], [2, 2]]
    exact_data = build_report_data(run)
    assert exact_data["weeklyTargets"]["softTargetGaps"] == []
    exact_html = render_report_html(exact_data)
    assert '<span class="gap-highlight">' not in exact_html
    assert '<p class="ok-banner">所有正職員工於各完整週皆已精準達成調整後週班型軟目標，無缺口或超標。</p>' in exact_html

    # Legacy report-2 preserves under-target-only behavior and renders cleanly under StrictUndefined.
    metrics["late"] = [[4, 3], [3, 3]]
    metrics["ac"] = [[2, 1], [1, 1]]
    metrics["early"] = [[1, 2], [2, 2]]
    legacy_r2 = build_report_data(run, template_version="report-2")
    assert len(legacy_r2["weeklyTargets"]["softTargetGaps"]) == 1
    assert legacy_r2["weeklyTargets"]["softTargetGaps"][0]["metricKey"] == "early"
    legacy_r2_html = render_report_html(legacy_r2)
    assert '<span class="">4/3</span>' in legacy_r2_html
    assert '<span class="">2/1</span>' in legacy_r2_html
    assert '<span class="gap-highlight">1/2</span>' in legacy_r2_html
    assert '<td class="num gap-highlight">-1</td>' in legacy_r2_html


def test_task_1_1_report_data_and_html_metrics_152_8_168():
    from scheduling.reporting import build_report_data, render_report_html

    run = _make_152_8_168_synthetic_run()
    data = build_report_data(run)

    assert data["templateVersion"] == "report-3"
    assert data["identity"]["runId"] == run["runId"]
    assert data["identity"]["resultId"] == run["resultId"]
    assert data["identity"]["solverStatus"] == "FEASIBLE"
    assert data["identity"]["stopReason"] == "TIME_LIMIT"

    # Hours & attainment for p1 (152 + 8 = 160 / cap 168 => 152/168 = 90.5%) and p2 (160, no backfill)
    by_num = {row["employeeNumber"]: row for row in data["hoursSummary"]}
    p1_row = by_num[1]
    assert p1_row["normalHours"] == "152"
    assert p1_row["backfillHours"] == "8"
    assert p1_row["hoursBreakdown"] == "152 + 8"
    assert p1_row["finalHours"] == "160"
    assert p1_row["capacityHours"] == "168"
    assert p1_row["attainment"]["hoursFraction"] == "152/168"
    assert p1_row["attainment"]["exactRatio"] == {"numerator": "19", "denominator": "21"}
    assert p1_row["attainment"]["percentText"] == "90.5%"
    # Singles: 1 involuntary (2026-11-03) and 1 voluntary (2026-11-02 PARTIAL_OFF -> A)
    assert p1_row["normalInvoluntarySingles"] == 1
    assert p1_row["normalVoluntarySingles"] == 1
    assert p1_row["normalTotalSingles"] == 2
    assert p1_row["finalInvoluntarySingles"] == 1

    # p2 has zero backfill -> display just normal value "160" without "+ 0"
    p2_row = by_num[2]
    assert p2_row["hoursBreakdown"] == "160"
    assert p2_row["finalHours"] == "160"
    assert p2_row["attainment"]["hoursFraction"] == "160/168"
    assert p2_row["normalInvoluntarySingles"] == 0
    assert p2_row["normalVoluntarySingles"] == 0

    # Weekly soft-target deficits (from Normal snapshot): p1 missed Week 1 late (2/3, -1) and Week 2 AC (1/2, -1)
    gaps = data["weeklyTargets"]["softTargetGaps"]
    assert len(gaps) == 2
    assert {(g["weekNumber"], g["metricKey"], g["target"], g["actual"], g["deficit"]) for g in gaps} == {
        (1, "late", 3, 2, 1),
        (2, "ac", 2, 1, 1),
    }

    # Saturday final summary (Final snapshot): p1 gained 2 backfill shifts -> 1 final Saturday pair
    sat = data["saturdayFinalSummary"]
    assert sat["snapshotScope"] == "FINAL"
    assert sat["finalSaturdayPairCount"] == 1
    sat_by_staff = {r["staffId"]: r for r in sat["rows"]}
    assert sat_by_staff[p1_row["staffId"]]["normalSaturdayShifts"] == 0
    assert sat_by_staff[p1_row["staffId"]]["finalSaturdayShifts"] == 2
    assert sat_by_staff[p1_row["staffId"]]["backfillSaturdayShifts"] == 2
    assert sat_by_staff[p1_row["staffId"]]["finalSaturdayPairs"] == 1

    # Role colors: only 小兒 is colored red; primary role 骨科 stays default black (None)
    assert len(data["legend"]["coloredRoles"]) == 1
    assert data["legend"]["coloredRoles"][0]["name"] == "小兒"
    assert data["legend"]["coloredRoles"][0]["color"] == "#cc0000"

    # Render HTML and verify all figures, XSS escaping, and print rules
    html = render_report_html(data)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "152 + 8" in html
    assert "160" in html
    assert "152/168" in html
    assert "90.5%" in html
    assert "未達軟目標" in html
    assert "週六最終分配" in html
    assert "待兼職補足剩餘名額" in html
    assert "@page" in html
    assert "size: A4 landscape" in html
    assert "print-color-adjust: exact" in html
    assert ".no-print" in html
    assert 'id="print-report-btn"' in html
    assert "列印／另存 PDF" in html
    assert "window.print()" in html
    assert "#cc0000" in html
    assert "#d9ead3" in html
    assert "#cfe2f3" in html


# ---------------------------------------------------------------------------
# Task 1.2: Report HTTP routes (READY / PENDING / FAILED / 404 / 410 /pdf),
#           startup recovery, AND UI-REQ-018 delta scenario:
#           Alpha HTML FAILS -> Beta published -> Alpha retry rebuilds Alpha's
#           HTML strictly from Alpha's frozen data (NOT Beta) with zero new runs!
# ---------------------------------------------------------------------------


def test_task_1_2_report_routes_states_recovery_and_stale_alpha_retry(tmp_path):
    from scheduling.reporting import build_report_data

    db_path = tmp_path / "reports_api.sqlite3"
    repo = Repository(db_path)
    scope = repo.workspace()

    # Publish Alpha (甲版) for 2026-11
    alpha_cfg = _make_schedule_month_config(
        month="2026-11",
        staff1_name="林甲舊版",
        mon_a_target=3,
        staff1_leave_days=[{"date": "2026-11-02", "kind": "FULL_OFF", "offShiftIds": []}],
    )
    saved_alpha, run_alpha = _publish_solved_run(repo, scope, alpha_cfg, base_id=None, seed=11)

    # Also create an unpublished QUEUED run to verify 409 RESULT_NOT_FINALIZED
    queued_run = repo.create_run(
        scope,
        configuration_id=saved_alpha["configurationId"],
        key=f"queued-{uuid4()}",
        seed=99,
        budget_ms=5000,
    )

    app = create_app(db_path, start_executor=False)
    with authenticated_client(app) as client:
        # 1. Unpublished run -> 409 RESULT_NOT_FINALIZED
        r_unpub = client.post(f"/api/runs/{queued_run['runId']}/report")
        assert r_unpub.status_code == 409
        assert r_unpub.json()["error"]["code"] == "RESULT_NOT_FINALIZED"
        repo.transition_run_state(
            scope,
            queued_run["runId"],
            expected_states=("QUEUED",),
            new_state="INTERRUPTED",
            progress={"phase": "INTERRUPTED", "stopReason": "TEST_RELEASED"},
        )

        # 2. Missing run / report -> 404; /pdf endpoint -> 410 SERVER_PDF_REMOVED
        assert client.post(f"/api/runs/{uuid4()}/report").status_code == 404
        assert client.get(f"/api/reports/{uuid4()}").status_code == 404
        missing_pdf_id = uuid4()
        r_gone = client.get(f"/api/reports/{missing_pdf_id}/pdf")
        assert r_gone.status_code == 410
        assert r_gone.json()["error"]["code"] == "SERVER_PDF_REMOVED"
        assert r_gone.json()["error"]["details"] == [{"printUrl": f"/api/reports/{missing_pdf_id}?print=1"}]
        assert client.post(f"/api/reports/{uuid4()}/retry").status_code == 404

        # 3. A saved legacy report remains accessible while the default resolves to report-3.
        legacy = client.post(f"/api/runs/{run_alpha['runId']}/report", json={"templateVersion": "report-1"})
        assert legacy.status_code == 200
        legacy_report = legacy.json()["data"]
        legacy_url = f"/api/reports/{legacy_report['reportId']}"
        legacy_html = client.get(legacy_url)
        assert legacy_html.status_code == 200
        assert "第 1 週（晚／AC／早／非自願單）" in legacy_html.text
        assert client.get(f"/api/runs/{run_alpha['runId']}").json()["data"]["report"] is None

        # Seed Alpha report-3 with FAILED HTML (frozen data READY) to test snapshot-bound retry after Beta is published
        alpha_frozen_data = build_report_data(repo.get_run(scope, run_alpha["runId"]))
        alpha_failed = repo.create_report(
            scope,
            result_id=run_alpha["resultId"],
            data=alpha_frozen_data,
            template_version="report-3",
            data_state="READY",
            html_state="FAILED",
            pdf_state="PENDING",
            error={"html": {"code": "HTML_RENDER_FAILED", "message": "simulated html render failure"}},
        )
        alpha_report_id = alpha_failed["reportId"]
        assert alpha_report_id != legacy_report["reportId"]
        assert client.get(legacy_url).text == legacy_html.text

        rv_alpha = client.get(f"/api/runs/{run_alpha['runId']}").json()["data"]
        assert rv_alpha["report"]["htmlState"] == "FAILED"
        assert rv_alpha["report"]["error"] is not None
        assert rv_alpha["report"]["printUrl"] == f"/api/reports/{alpha_report_id}?print=1"

        r_alpha_html_failed = client.get(f"/api/reports/{alpha_report_id}")
        assert r_alpha_html_failed.status_code == 409
        assert r_alpha_html_failed.json()["error"]["code"] == "REPORT_NOT_READY"

        # 4. Publish Beta (乙版) for the SAME month while Alpha HTML is FAILED!
        beta_cfg = _make_schedule_month_config(
            month="2026-11",
            staff1_name="林乙新版",
            mon_a_target=2,
            staff1_leave_days=[],
        )
        for s_new, s_old in zip(beta_cfg["staff"], saved_alpha["configuration"]["staff"], strict=True):
            s_new["employeeNumber"] = s_old["employeeNumber"]
        _, run_beta = _publish_solved_run(
            repo, scope, beta_cfg, base_id=saved_alpha["configurationId"], seed=22
        )
        assert run_beta["resultId"] != run_alpha["resultId"]
        runs_before_retry = repo.list_runs(scope, "2026-11")["total"]
        assert runs_before_retry == 3  # Alpha + queued + Beta

        # 5. Retry Alpha HTML -> rebuilds strictly from Alpha's frozen data (林甲舊版, NOT 林乙新版) with zero new runs!
        r_retry = client.post(f"/api/reports/{alpha_report_id}/retry")
        assert r_retry.status_code == 200
        retry_meta = r_retry.json()["data"]
        assert retry_meta["reportId"] == alpha_report_id
        assert retry_meta["resultId"] == run_alpha["resultId"]
        assert retry_meta["htmlState"] == "READY"

        r_alpha_html = client.get(f"/api/reports/{alpha_report_id}")
        assert r_alpha_html.status_code == 200
        assert "text/html" in r_alpha_html.headers["content-type"]
        alpha_html_text = r_alpha_html.text
        assert "林甲舊版" in alpha_html_text
        assert "林乙新版" not in alpha_html_text
        assert run_alpha["resultId"] in alpha_html_text
        assert "第 1 週（11/1～11/7）" in alpha_html_text
        assert '<th scope="col" class="boundary-week">第 5 週（11/29～12/5）</th>' in alpha_html_text

        # /pdf endpoint always returns 410 SERVER_PDF_REMOVED
        r_pdf_gone = client.get(f"/api/reports/{alpha_report_id}/pdf")
        assert r_pdf_gone.status_code == 410
        assert r_pdf_gone.json()["error"]["code"] == "SERVER_PDF_REMOVED"

        # Verify persisted report still points to the Alpha result and no new runs were created.
        persisted = repo.get_report(scope, alpha_report_id)
        assert persisted is not None
        assert persisted["resultId"] == run_alpha["resultId"]
        assert persisted["runId"] == run_alpha["runId"]
        assert persisted["templateVersion"] == "report-3"
        assert persisted["htmlState"] == "READY"
        assert repo.list_runs(scope, "2026-11")["total"] == runs_before_retry

        # 6. Cross-workspace isolation: report from another workspace is 404 in LOCAL workspace
        other_scope = str(uuid4())
        with repo.connect() as db:
            db.execute("INSERT INTO workspaces VALUES (?,?,?)", (other_scope, "LOCAL", datetime.now(UTC).isoformat()))
        other_cfg = _make_schedule_month_config(month="2026-11", staff1_name="他院人員")
        id_remap = {p["staffId"]: str(uuid4()) for p in other_cfg["staff"]}
        for p in other_cfg["staff"]:
            p["staffId"] = id_remap[p["staffId"]]
        for f in other_cfg["fixedAssignments"]:
            f["staffId"] = id_remap[f["staffId"]]
        for req in other_cfg["requests"]:
            req["staffId"] = id_remap[req["staffId"]]
        _, other_run = _publish_solved_run(repo, other_scope, other_cfg, seed=33)
        other_rep = repo.create_report(
            other_scope,
            result_id=other_run["resultId"],
            data={"ok": True},
            html="<html>other</html>",
            html_state="READY",
        )
        assert client.get(f"/api/reports/{other_rep['reportId']}").status_code == 404
        assert client.post(f"/api/reports/{other_rep['reportId']}/retry").status_code == 404


def test_task_1_2_startup_recovery_resets_stale_building_reports(tmp_path):
    from scheduling.report_service import ReportService

    db_path = tmp_path / "recover_reports.sqlite3"
    repo = Repository(db_path)
    scope = repo.workspace()
    cfg = _make_schedule_month_config(month="2026-11", staff1_name="復原測試員")
    _, run = _publish_solved_run(repo, scope, cfg, seed=5)

    rep = repo.create_report(
        scope,
        result_id=run["resultId"],
        data={"month": "2026-11"},
        html=None,
        html_state="BUILDING",
        pdf_state="PENDING",
    )
    assert rep["htmlState"] == "BUILDING"

    svc = ReportService(repo)
    recovered = svc.start()
    try:
        assert rep["reportId"] in recovered["resetHtmlReportIds"]
        after = repo.get_report(scope, rep["reportId"])
        assert after is not None
        assert after["htmlState"] == "PENDING"
        assert after["pdfState"] == "PENDING"
    finally:
        svc.stop()


# ---------------------------------------------------------------------------
# Task 1.3 (Backend): Print-ready HTML verification — CJK system font stack,
#           @media print A4 landscape & .no-print, pastel tints, red role color,
#           CSP SHA-256 hash script, and D-API-01 zero-ortools/playwright boundaries
# ---------------------------------------------------------------------------


def test_task_1_3_print_ready_html_cjk_pagination_colors_and_csp():
    from scheduling.reporting import REPORT_HTML_META_CSP, build_report_data, render_report_html

    run = _make_152_8_168_synthetic_run()
    run["inputSnapshot"]["configuration"]["staff"][0]["name"] = "林甲測試"
    data = build_report_data(run)
    html = render_report_html(data)

    for expected_snippet in (
        "2026-11",
        "月班表",
        "林甲測試",
        "陳乙",
        "152",
        "160",
        "168",
        "90.5%",
        "週六最終分配",
        "PingFang TC",
        "Microsoft JhengHei",
        "Noto Sans TC",
        "size: A4 landscape",
        "print-color-adjust: exact",
        ".no-print",
        "break-before: page",
        "列印／另存 PDF",
        'id="print-report-btn"',
        REPORT_HTML_META_CSP,
        "#cfe2f3",
        "#d9ead3",
        "#cc0000",
    ):
        assert expected_snippet in html, f"Missing {expected_snippet!r} in rendered HTML"
    assert "frame-ancestors" not in html


def test_task_1_3_d_api_01_reporting_module_boundaries():
    """D-API-01: reporting.py has zero ortools/sqlite3/fastapi/playwright; report_service & api have zero ortools/playwright."""
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(root / "src")}

    code_reporting = (
        "import sys; import scheduling.reporting; "
        "bad = [m for m in sys.modules if m == 'ortools' or m.startswith('ortools.') "
        "or m == 'sqlite3' or m.startswith('sqlite3.') "
        "or m == 'fastapi' or m.startswith('fastapi.') "
        "or m == 'playwright' or m.startswith('playwright.')]; "
        "assert not bad, f'Forbidden imports in reporting.py: {bad}'"
    )
    proc1 = subprocess.run([sys.executable, "-c", code_reporting], env=env, capture_output=True, text=True)
    assert proc1.returncode == 0, proc1.stderr

    code_service_api = (
        "import sys; import scheduling.report_service, scheduling.api; "
        "bad = [m for m in sys.modules if m == 'ortools' or m.startswith('ortools.') "
        "or m == 'playwright' or m.startswith('playwright.')]; "
        "assert not bad, f'Forbidden ortools/playwright imports in report_service/api: {bad}'"
    )
    proc2 = subprocess.run([sys.executable, "-c", code_service_api], env=env, capture_output=True, text=True)
    assert proc2.returncode == 0, proc2.stderr


def test_review_hardening_status_codes_html_failed_retry_and_security_headers(tmp_path):
    from scheduling.reporting import REPORT_HTML_CSP, build_report_data

    db_path = tmp_path / "hardening_api.sqlite3"
    repo = Repository(db_path)
    scope = repo.workspace()
    cfg = _make_schedule_month_config(month="2026-11", staff1_name="狀態檢核員")
    _, run = _publish_solved_run(repo, scope, cfg, seed=71)

    # Seed a report whose HTML failed synchronously while data is frozen READY
    frozen_data = build_report_data(run)
    rep = repo.create_report(
        scope,
        result_id=run["resultId"],
        data=frozen_data,
        data_state="READY",
        html_state="FAILED",
        pdf_state="PENDING",
        error={"html": {"code": "HTML_RENDER_FAILED", "message": "simulated html failure"}},
    )
    rid = rep["reportId"]

    app = create_app(db_path, start_executor=False)
    with authenticated_client(app) as client:
        # Unsupported templateVersion -> 422
        r_bad_tpl = client.post(f"/api/runs/{run['runId']}/report", json={"templateVersion": "report-99"})
        assert r_bad_tpl.status_code == 422

        # POST /report when HTML is already FAILED -> 409 (not misleading 202)
        r_existing_failed = client.post(f"/api/runs/{run['runId']}/report")
        assert r_existing_failed.status_code == 409
        assert r_existing_failed.json()["error"]["code"] == "REPORT_NOT_READY"

        # Retrying deprecated pdf artifact -> 422 validation error
        r_pdf_only = client.post(f"/api/reports/{rid}/retry", json={"artifacts": ["pdf"]})
        assert r_pdf_only.status_code == 422

        # Retrying html -> rebuilds HTML from frozen data synchronously -> 200 READY
        r_html_retry = client.post(f"/api/reports/{rid}/retry", json={"artifacts": ["html"]})
        assert r_html_retry.status_code == 200
        assert r_html_retry.json()["data"]["htmlState"] == "READY"

        # Verify CSP + nosniff + Cache-Control headers on HTML and 410 on /pdf
        r_html = client.get(f"/api/reports/{rid}")
        assert r_html.status_code == 200
        assert r_html.headers.get("x-content-type-options") == "nosniff"
        assert r_html.headers.get("content-security-policy") == REPORT_HTML_CSP
        assert r_html.headers.get("cache-control") == "no-store"

        r_pdf = client.get(f"/api/reports/{rid}/pdf")
        assert r_pdf.status_code == 410
        assert r_pdf.json()["error"]["code"] == "SERVER_PDF_REMOVED"


def test_review_hardening_zero_capacity_and_css_safety():
    from scheduling.reporting import build_report_data, render_report_html

    # Zero-capacity staff, default-black primary role token (no inline color), and CSS injection safety
    syn = _make_152_8_168_synthetic_run()
    syn["finalSnapshot"]["staffSummaries"][1]["capacityMinutes"] = 0
    syn["finalSnapshot"]["staffSummaries"][1]["normalRatio"] = None
    data = build_report_data(syn)
    assert data["hoursSummary"][1]["attainment"]["displayText"] == "不適用"

    # Inject a malicious CSS payload into persisted report_data before rendering HTML
    tampered = deepcopy(data)
    tampered["legend"]["sourceTints"]["clinicClosure"] = "red; background-image: url(https://evil.example/x)"
    html = render_report_html(tampered)
    assert "evil.example" not in html
    assert "Content-Security-Policy" in html
    # Primary role 骨科 token A has NO inline color style; explicit role 小兒 token C has #cc0000
    assert "<span>A</span>" in html
    assert '<span style="color: #cc0000">C</span>' in html


def test_review_hardening_post_publish_hook_failure_preserves_schedule(tmp_path):
    from scheduling.runner import RunExecutor

    db_path = tmp_path / "hook_isolation.sqlite3"
    repo = Repository(db_path)
    scope = repo.workspace()
    cfg = _make_schedule_month_config(month="2026-11", staff1_name="掛鉤隔離員")
    saved = repo.save(scope, Configuration.model_validate(cfg), None, f"save-{uuid4()}")
    run = repo.create_run(
        scope,
        configuration_id=saved["configurationId"],
        key=f"run-{uuid4()}",
        seed=91,
        budget_ms=10_000,
    )

    hook_called = threading.Event()

    def failing_hook(_scope: str, _run_id: str) -> None:
        hook_called.set()
        raise RuntimeError("Simulated report subsystem failure after publish")

    executor = RunExecutor(repo, on_run_published=failing_hook)
    executor.start()
    try:
        executor.notify()
        assert hook_called.wait(timeout=20.0)
        deadline = time.monotonic() + 5.0
        final_run = None
        while time.monotonic() < deadline:
            final_run = repo.get_run(scope, run["runId"])
            if final_run and final_run["jobState"] == "COMPLETED":
                break
            time.sleep(0.05)
        assert final_run is not None
        assert final_run["jobState"] == "COMPLETED"
        assert final_run["outcome"] == "SOLVED"
        assert final_run["hasFinalSolution"] is True
        assert final_run["resultId"] is not None
    finally:
        executor.stop()

