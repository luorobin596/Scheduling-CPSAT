"""Shared pure-backend builders, independent verification, and report writers for staffing certification tests.

Zero database, HTTP API, frontend, reporting, or mail dependencies.
Reports are only written to disk when STAFFING_REPORT_DIR is explicitly set,
preventing test runs from dirtying the git working tree.
"""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import date
import json
import os
from pathlib import Path
import random
from typing import Any

from scheduling.backfill import MonthScheduleResult
from scheduling.contracts import Configuration, IndependentSlot
from scheduling.scoring import objective_names, score as independent_score
from scheduling.snapshots import verify_final_snapshot
from tests.conftest import uid


# ---------------------------------------------------------------------------
# Deterministic IDs (mirroring docs/clinic-profile.md structure)
# ---------------------------------------------------------------------------

SHIFT_A = uid(8101)  # 早 08:00-12:00 (240m)
SHIFT_B = uid(8102)  # 午 13:30-17:30 (240m)
SHIFT_C = uid(8103)  # 晚 17:30-21:30 (240m)

ROLE_ORTHO = uid(8201)  # 骨科
ROLE_PEDS = uid(8202)   # 小兒（兒童）
ROLE_REHAB = uid(8203)  # 復健（多職務與共享計數情境）


# ---------------------------------------------------------------------------
# Pure-backend configuration builders
# ---------------------------------------------------------------------------


def month_open_dates(
    month: str,
    closed_weekdays: set[int],
    closed_dates: set[str] = frozenset(),
) -> list[str]:
    """Return ISO date strings of open in-month days (weekday convention: 0=Sun..6=Sat)."""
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


def base_ortho_config(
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
    open_dates = month_open_dates(month, set(closed_wds), set(c_dates))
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


def add_peds_role_and_fixed(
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


def clinic_december_2026_real_requests(cfg: dict[str, Any]) -> list[dict[str, Any]]:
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


def build_clinic_profile_config(
    *,
    month: str = "2026-12",
    closed_dates: list[str] | None = None,
    use_real_requests: bool = False,
) -> dict[str, Any]:
    """Build exact docs/clinic-profile.md configuration (5 FT, Ortho + 4 fixed Peds, auto dailyDistinct, all-role backfill)."""
    cfg = base_ortho_config(
        month=month,
        n=3,
        staff_count=5,
        leave_days=0,
        closed_dates=closed_dates,
    )
    add_peds_role_and_fixed(cfg, qualified_indices=(1, 2), allow_substitution=True)
    # Match docs/clinic-profile.md: auto-derived dailyDistinctMinimums, all-role backfill default, presentation colors
    cfg["coverage"]["dailyDistinctMinimums"] = []
    cfg["roleBindings"] = {"extraRoleIds": [ROLE_ORTHO, ROLE_PEDS], "specialPairRoleId": ROLE_ORTHO}
    cfg["presentation"] = {
        "roleTextColors": {ROLE_PEDS: "#cc0000"},
        "sourceColors": {
            "personal": "#cfe2f3",
            "systemRest": "#d9ead3",
            "extra": "#d9ead3",
            "roleClosure": "#f4cccc",
            "clinicClosure": "#d9d9d9",
        },
    }
    if use_real_requests:
        cfg["requests"] = clinic_december_2026_real_requests(cfg)
    return cfg


def spread_full_off_requests(
    cfg: dict[str, Any],
    *,
    month: str,
    leave_days: int = 2,
    max_same_day: int = 2,
    seed: int = 7,
    closed_dates: set[str] = frozenset(),
) -> list[dict[str, Any]]:
    """Generate realistic full-day leaves capping simultaneous same-day absences."""
    closed_wds = set(cfg["calendar"]["closedWeekdays"])
    open_dates = month_open_dates(month, closed_wds, closed_dates)
    rnd = random.Random(seed)
    used: Counter[str] = Counter()
    requests: list[dict[str, Any]] = []
    for s in cfg["staff"]:
        pool = [d for d in open_dates if used[d] < max_same_day]
        chosen = sorted(rnd.sample(pool, min(leave_days, len(pool)))) if leave_days > 0 else []
        for d in chosen:
            used[d] += 1
        requests.append(
            {
                "staffId": s["staffId"],
                "submissionState": "SUBMITTED",
                "days": [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in chosen],
            }
        )
    return requests


def build_n2_buffered_config(month: str = "2026-12") -> dict[str, Any]:
    """Build N=2 / 3-staff config where each in-month week has >=2 distinct weekday leave buffers.

    For N=2 with 3 FT staff, any weekday where all 3 work 2 shifts forces 3-2=1 AC.
    With >=2 distinct weekday leave days per week (consuming staff's monthly free-leave allowance),
    forced weekly AC drops to <=3 so all 3 staff can hit exact 1 AC / 3 late / 2 early.
    """
    cfg = base_ortho_config(month=month, n=2, staff_count=3, leave_days=0)
    open_dates = month_open_dates(month, {0})
    # Group weekdays by Sunday-Saturday week bucket
    weeks: dict[tuple[int, int], list[str]] = {}
    for ds in open_dates:
        d = date.fromisoformat(ds)
        if d.weekday() < 5:  # Mon..Fri
            # Sunday-based week key
            iso = d.isocalendar()
            weeks.setdefault((iso.year, iso.week), []).append(ds)

    per_staff_days: list[list[str]] = [[], [], []]
    turn = 0
    for week_key in sorted(weeks):
        w_days = weeks[week_key]
        # Assign up to 2 distinct weekdays in each full week (1 if short boundary week)
        picks = w_days[:2] if len(w_days) >= 4 else w_days[:1]
        for ds in picks:
            per_staff_days[turn % 3].append(ds)
            turn += 1

    cfg["requests"] = [
        {
            "staffId": cfg["staff"][i]["staffId"],
            "submissionState": "SUBMITTED",
            "days": [{"date": ds, "kind": "FULL_OFF", "offShiftIds": []} for ds in sorted(per_staff_days[i])],
        }
        for i in range(3)
    ]
    return cfg


def build_shared_dual_config(
    *,
    month: str = "2026-12",
    n: int = 3,
    staff_count: int = 5,
    leave_days: int = 3,
    leave_seed: int = 7,
) -> dict[str, Any]:
    """Build a SHARED counting-mode clinic with Orthopedics + Rehab sharing slot capacity."""
    cfg = base_ortho_config(
        month=month,
        n=n,
        staff_count=staff_count,
        leave_days=leave_days,
        leave_seed=leave_seed,
    )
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
                        {"roleId": ROLE_REHAB, "minimumCount": 1, "maximumCount": 1},
                    ],
                }
            )
    cfg["coverage"] = {"countingMode": "SHARED", "slots": shared_slots, "dailyDistinctMinimums": []}
    cfg["roleBindings"] = {"extraRoleIds": [ROLE_ORTHO, ROLE_REHAB], "specialPairRoleId": ROLE_ORTHO}
    return cfg


def build_three_role_uneven_config(month: str = "2026-12") -> dict[str, Any]:
    """Build a 3-role (Ortho/Rehab/Peds) 6-staff clinic with uneven qualifications."""
    cfg = base_ortho_config(month=month, n=3, staff_count=6, leave_days=2, leave_seed=9)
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
    return cfg


def build_two_shift_config(month: str = "2026-12") -> dict[str, Any]:
    """Build a two-shift clinic (Morning A / Evening C only) with Mon-Sat open."""
    cfg = base_ortho_config(
        month=month,
        n=3,
        staff_count=5,
        leave_days=3,
        leave_seed=7,
        ac_target=1,
        other_late_target=2,
        early_target=2,
    )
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
    return cfg


# ---------------------------------------------------------------------------
# Independent verification & metrics extraction
# ---------------------------------------------------------------------------


def sum_deficit(actual: tuple[tuple[int, ...], ...], target: tuple[tuple[int, ...], ...]) -> int:
    return sum(
        max(0, t - a)
        for ra, rt in zip(actual, target, strict=True)
        for a, t in zip(ra, rt, strict=True)
    )


def sum_two_sided_deviation(actual: tuple[tuple[int, ...], ...], target: tuple[tuple[int, ...], ...]) -> int:
    return sum(
        abs(a - t)
        for ra, rt in zip(actual, target, strict=True)
        for a, t in zip(ra, rt, strict=True)
    )


def compute_shortfall(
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
                assigned = counts_by_shift_role[(d.date, slot.shift_id, slot.role_id)]
                shortfall += max(0, slot.target_count - assigned)
            else:
                total_target += slot.target_count
                assigned = counts_by_shift[(d.date, slot.shift_id)]
                shortfall += max(0, slot.target_count - assigned)
    return shortfall, total_target


def verify_feasible_result(res: MonthScheduleResult, case_id: str) -> dict[str, Any]:
    """Run full pure-Python two-stage verification and extract auditable metrics."""
    assert res.status in ("OPTIMAL", "FEASIBLE"), f"{case_id} expected feasible, got {res.status}: {res.diagnostics}"
    assert res.validation_errors == (), f"{case_id} engine validation errors: {res.validation_errors}"
    assert res.normal_snapshot is not None and res.final_snapshot is not None, f"{case_id} missing snapshots"

    ns = res.normal_snapshot
    fs = res.final_snapshot

    # Full independent two-stage verification (normal + final + CPF-REQ-024 backfill weekly-target guardrail)
    ind_errors = verify_final_snapshot(res.month_input, ns, fs)
    assert ind_errors == (), f"{case_id} independent verify_final_snapshot failed: {ind_errors[:5]}"

    # Exact objective score parity
    recomputed = independent_score(ns.metrics, ac_priority=ns.ac_priority)
    assert recomputed == ns.score, f"{case_id} objective score mismatch"

    # Backfill non-regression
    norm_s, tot = compute_shortfall(res.month_input.config, res.month_input.days, ns.actual_assignments, ns.role_closures)
    fin_s, _ = compute_shortfall(res.month_input.config, res.month_input.days, fs.assignments, ns.role_closures)
    assert fin_s <= norm_s, f"{case_id} backfill worsened shortfall: {norm_s} -> {fin_s}"

    # Verify score[6], score[8], score[13] match direct metric computations
    late_def = sum_deficit(ns.metrics.late, ns.metrics.late_targets)
    ac_dev = sum_two_sided_deviation(ns.metrics.ac, ns.metrics.ac_targets)
    early_def = sum_deficit(ns.metrics.early, ns.metrics.early_targets)
    assert int(ns.score[6]) == late_def, f"{case_id} L07 mismatch"
    assert int(ns.score[8]) == ac_dev, f"{case_id} L09 two-sided AC mismatch"
    assert int(ns.score[11 if ns.ac_priority else 13]) == early_def, f"{case_id} early deficit mismatch"

    final_hours = sorted(s.final_minutes / 60.0 for s in fs.staff_summaries)
    min_h = round(final_hours[0], 2) if final_hours else 0.0
    max_h = round(final_hours[-1], 2) if final_hours else 0.0
    names = objective_names(ns.ac_priority)
    next_layer = names[ns.proven_prefix] if ns.proven_prefix < len(names) else f"ALL_{len(names)}_PROVEN"

    return {
        "proven_prefix": ns.proven_prefix,
        "next_unproven_layer": next_layer,
        "late_deficit": late_def,
        "ac_deviation": ac_dev,
        "early_deficit": early_def,
        "normal_shortfall": norm_s,
        "final_shortfall": fin_s,
        "total_target": tot,
        "backfill_count": len(fs.backfill_assignments),
        "singles_r": int(ns.score[0]),
        "ratio_r_pct": round(float(ns.score[2]) * 100.0, 2),
        "final_hours_min": min_h,
        "final_hours_max": max_h,
        "final_hours_spread": round(max_h - min_h, 2),
        "role_closures": len(ns.role_closures),
    }


# ---------------------------------------------------------------------------
# Env-gated report writers (never dirty git when STAFFING_REPORT_DIR is unset)
# ---------------------------------------------------------------------------


def report_dir_from_env() -> Path | None:
    raw = os.environ.get("STAFFING_REPORT_DIR", "").strip()
    if not raw:
        return None
    path = Path(raw)
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_json_report(filename: str, payload: Any) -> Path | None:
    out_dir = report_dir_from_env()
    if out_dir is None:
        return None
    target = out_dir / filename
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def write_certification_markdown(filename: str, records: list[dict[str, Any]], *, title: str) -> Path | None:
    out_dir = report_dir_from_env()
    if out_dir is None:
        return None
    lines = [
        f"# {title}",
        "",
        f"- 總執行案例數：`{len(records)}`",
        "",
        "| 編號 | 分區 | 情境說明 | 狀態 | 已證層 | 卡住/停止層 | 耗時(s) | 正常→最終缺班 | 回補 | 晚/AC雙向/早 | 達成率R(%) | 最終工時(h) | 備註 |",
        "|---|---|---|---|---:|---|---:|---|---:|---|---:|---|---|",
    ]
    for r in records:
        if r["status"] in ("OPTIMAL", "FEASIBLE"):
            proven = f"{r['proven_prefix']}/19"
            nxt = r.get("next_unproven_layer", "—")
            sf = f"{r['normal_shortfall']}→{r['final_shortfall']}/{r['total_target']}"
            targets = f"{r['late_deficit']}/{r['ac_deviation']}/{r['early_deficit']}"
            ratio_r = f"{r['ratio_r_pct']:.2f}"
            hrs = f"{r['final_hours_min']:g}-{r['final_hours_max']:g}"
        else:
            proven = "—"
            nxt = "—"
            sf = "—"
            targets = "—"
            ratio_r = "—"
            hrs = "—"
        note = r.get("note") or (", ".join(r.get("diagnostics", ())) or "—")
        lines.append(
            f"| {r['case_id']} | {r['zone']} | {r['description']} | {r['status']} | {proven} | {nxt} | "
            f"{r['elapsed_s']:.2f} | {sf} | {r.get('backfill_count', 0)} | {targets} | {ratio_r} | {hrs} | {note} |"
        )
    target = out_dir / filename
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target
