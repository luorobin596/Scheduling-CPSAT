"""Regression tests for CPF-REQ-018 two-sided AC deviation on the 2027-01 clinic case.

Seeds 8, 9, and 12 previously produced all-staff 2-AC weeks ([2, 2, 2, 2, 2]) in normal
schedules when target was 1 because L09-L10 only penalized under-target AC deficits.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest

from scheduling.backfill import solve_full_month
from scheduling.contracts import Configuration
from scheduling.scoring import extract_month_metrics, score as independent_score
from scheduling.snapshots import verify_final_snapshot
from tests.conftest import uid


SHIFT_A = uid(9001)  # 早 08:00-12:00 (240m)
SHIFT_B = uid(9002)  # 午 13:30-17:30 (240m)
SHIFT_C = uid(9003)  # 晚 17:30-21:30 (240m)

ROLE_ORTHO = uid(9101)  # 骨科
ROLE_PEDS = uid(9102)   # 兒童

STAFF_11 = uid(9211)  # 玉
STAFF_12 = uid(9212)  # 嘉
STAFF_13 = uid(9213)  # 卉
STAFF_14 = uid(9214)  # 趙
STAFF_15 = uid(9215)  # 崴


def _build_clinic_january_2027_config() -> Configuration:
    weekly_open = [
        {"weekday": wd, "shiftIds": [SHIFT_A, SHIFT_B, SHIFT_C]} for wd in (1, 2, 3, 4, 5)
    ] + [{"weekday": 6, "shiftIds": [SHIFT_A, SHIFT_B]}]
    peds_weekly_open = [
        {"weekday": 1, "shiftIds": [SHIFT_C]},
        {"weekday": 3, "shiftIds": [SHIFT_C]},
        {"weekday": 4, "shiftIds": [SHIFT_B, SHIFT_C]},
    ]
    slots: list[dict[str, Any]] = []
    for wd in (1, 2, 3, 4, 5):
        for sid in (SHIFT_A, SHIFT_B, SHIFT_C):
            slots.append(
                {
                    "weekday": wd,
                    "shiftId": sid,
                    "targetCount": 3,
                    "minimumFullTime": 1,
                    "maximumCount": 3,
                    "roleId": ROLE_ORTHO,
                }
            )
    slots.append(
        {
            "weekday": 6,
            "shiftId": SHIFT_A,
            "targetCount": 3,
            "minimumFullTime": 1,
            "maximumCount": 3,
            "roleId": ROLE_ORTHO,
        }
    )
    slots.append(
        {
            "weekday": 6,
            "shiftId": SHIFT_B,
            "targetCount": 2,
            "minimumFullTime": 1,
            "maximumCount": 2,
            "roleId": ROLE_ORTHO,
        }
    )
    for wd, sid in ((1, SHIFT_C), (3, SHIFT_C), (4, SHIFT_B), (4, SHIFT_C)):
        slots.append(
            {
                "weekday": wd,
                "shiftId": sid,
                "targetCount": 1,
                "minimumFullTime": 1,
                "maximumCount": 1,
                "roleId": ROLE_PEDS,
            }
        )

    staff = [
        {
            "staffId": STAFF_11,
            "employeeNumber": 11,
            "name": "玉",
            "employmentType": "FT",
            "roleIds": [ROLE_ORTHO],
            "availableWeekly": deepcopy(weekly_open),
        },
        {
            "staffId": STAFF_12,
            "employeeNumber": 12,
            "name": "嘉",
            "employmentType": "FT",
            "roleIds": [ROLE_ORTHO, ROLE_PEDS],
            "availableWeekly": deepcopy(weekly_open),
        },
        {
            "staffId": STAFF_13,
            "employeeNumber": 13,
            "name": "卉",
            "employmentType": "FT",
            "roleIds": [ROLE_ORTHO, ROLE_PEDS],
            "availableWeekly": deepcopy(weekly_open),
        },
        {
            "staffId": STAFF_14,
            "employeeNumber": 14,
            "name": "趙",
            "employmentType": "FT",
            "roleIds": [ROLE_ORTHO],
            "availableWeekly": deepcopy(weekly_open),
        },
        {
            "staffId": STAFF_15,
            "employeeNumber": 15,
            "name": "崴",
            "employmentType": "FT",
            "roleIds": [ROLE_ORTHO],
            "availableWeekly": deepcopy(weekly_open),
        },
    ]

    fixed_assignments = [
        {
            "templateId": uid(9801),
            "weekday": 1,
            "shiftId": SHIFT_C,
            "roleId": ROLE_PEDS,
            "staffId": STAFF_13,
            "allowSubstitution": True,
        },
        {
            "templateId": uid(9802),
            "weekday": 3,
            "shiftId": SHIFT_C,
            "roleId": ROLE_PEDS,
            "staffId": STAFF_12,
            "allowSubstitution": True,
        },
        {
            "templateId": uid(9803),
            "weekday": 4,
            "shiftId": SHIFT_B,
            "roleId": ROLE_PEDS,
            "staffId": STAFF_12,
            "allowSubstitution": True,
        },
        {
            "templateId": uid(9804),
            "weekday": 4,
            "shiftId": SHIFT_C,
            "roleId": ROLE_PEDS,
            "staffId": STAFF_13,
            "allowSubstitution": True,
        },
    ]

    def full_off(day: int) -> dict[str, Any]:
        return {"date": f"2027-01-{day:02d}", "kind": "FULL_OFF", "offShiftIds": []}

    def c_off(day: int) -> dict[str, Any]:
        return {"date": f"2027-01-{day:02d}", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]}

    requests = [
        {
            "staffId": STAFF_11,
            "submissionState": "SUBMITTED",
            "days": [full_off(d) for d in (5, 6, 7, 8, 9, 23)]
            + [c_off(d) for d in (4, 11, 13, 22, 25, 27)],
        },
        {
            "staffId": STAFF_12,
            "submissionState": "SUBMITTED",
            "days": [full_off(d) for d in (6, 7, 8, 9, 11)] + [c_off(13)],
        },
        {
            "staffId": STAFF_13,
            "submissionState": "SUBMITTED",
            "days": [full_off(9)],
        },
        {
            "staffId": STAFF_14,
            "submissionState": "SUBMITTED",
            "days": [full_off(d) for d in (11, 18, 30)],
        },
        {
            "staffId": STAFF_15,
            "submissionState": "SUBMITTED",
            "days": [full_off(25)] + [c_off(d) for d in (15, 29)],
        },
    ]

    return Configuration.model_validate(
        {
            "schemaVersion": 1,
            "calendar": {"timezone": "Asia/Taipei", "closedWeekdays": [0], "weeklyOpen": weekly_open},
            "shifts": [
                {"shiftId": SHIFT_A, "name": "早", "startTime": "08:00", "endTime": "12:00", "paidMinutes": 240},
                {"shiftId": SHIFT_B, "name": "午", "startTime": "13:30", "endTime": "17:30", "paidMinutes": 240},
                {"shiftId": SHIFT_C, "name": "晚", "startTime": "17:30", "endTime": "21:30", "paidMinutes": 240},
            ],
            "roles": [
                {"roleId": ROLE_ORTHO, "name": "骨科", "weeklyOpen": deepcopy(weekly_open)},
                {"roleId": ROLE_PEDS, "name": "兒童", "weeklyOpen": peds_weekly_open},
            ],
            "coverage": {"countingMode": "INDEPENDENT", "slots": slots},
            "staff": staff,
            "fixedAssignments": fixed_assignments,
            "period": {"month": "2027-01", "closedDates": ["2027-01-01", "2027-01-02"]},
            "requests": requests,
            "mode": "COMFORT",
            "roleBindings": {"extraRoleIds": [ROLE_ORTHO, ROLE_PEDS], "specialPairRoleId": ROLE_ORTHO},
            "comfortPolicy": {
                "applicableWeekdays": [1, 2, 3, 4, 5],
                "acTarget": 1,
                "otherLateTarget": 2,
                "earlyTarget": 2,
                "patternMapping": {
                    "late": [[SHIFT_A, SHIFT_C], [SHIFT_B, SHIFT_C], [SHIFT_C]],
                    "early": [[SHIFT_A, SHIFT_B], [SHIFT_A], [SHIFT_B]],
                    "combination": [SHIFT_A, SHIFT_C],
                    "other": [[SHIFT_B, SHIFT_C], [SHIFT_A, SHIFT_B]],
                },
            },
            "presentation": {
                "roleTextColors": {ROLE_PEDS: "#cc0000"},
                "sourceColors": {
                    "personal": "#cfe2f3",
                    "systemRest": "#d9ead3",
                    "extra": "#d9ead3",
                    "roleClosure": "#f4cccc",
                    "clinicClosure": "#d9d9d9",
                },
            },
        }
    )


@pytest.mark.parametrize("seed", (8, 9, 12))
def test_clinic_2027_01_avoids_spurious_two_ac_weeks(seed: int) -> None:
    cfg = _build_clinic_january_2027_config()
    result = solve_full_month(cfg, seed=seed, total_budget_seconds=20.0, stop_after_layer=16)

    assert result.status in ("OPTIMAL", "FEASIBLE")
    assert result.validation_errors == ()
    ns = result.normal_snapshot
    fs = result.final_snapshot
    assert ns is not None and fs is not None
    assert ns.proven_prefix >= 16
    assert ns.score == independent_score(ns.metrics)
    assert verify_final_snapshot(result.month_input, ns, fs) == ()

    # L09-L10 two-sided AC deviation must be proven 0 across every week.
    assert ns.score[8] == 0
    assert ns.score[9] == 0
    assert ns.metrics.ac == ns.weekly_targets.ac_targets

    # Backfill must preserve AC <= 1 across every week as well.
    final_metrics, _ = extract_month_metrics(
        result.month_input, fs.assignments, ns.virtual_assignments, weekly_targets=ns.weekly_targets
    )
    for week_ac in final_metrics.ac:
        assert max(week_ac) <= 1
