from copy import deepcopy
from tests.conftest import uid

import pytest
from pydantic import ValidationError

from scheduling.contracts import Configuration


def test_shared_three_includes_role_minimum(artificial):
    config = Configuration.model_validate(artificial)
    assert config.coverage.slots[0].target_count == 3
    assert config.coverage.slots[0].role_requirements[1].minimum_count == 1
    assert config.model_dump(mode="json", by_alias=True) == artificial


def test_independent_mode_and_fixed_four_hour_shift_contract(artificial):
    artificial["shifts"][0].update(startTime="08:00", endTime="12:00", paidMinutes=240)
    artificial["coverage"] = {
        "countingMode": "INDEPENDENT",
        "slots": [
            {"weekday": 1, "shiftId": uid(1), "roleId": uid(2), "targetCount": 3, "minimumFullTime": 1, "maximumCount": 3},
            {"weekday": 1, "shiftId": uid(1), "roleId": uid(3), "targetCount": 1, "minimumFullTime": 1, "maximumCount": 1},
        ],
        "dailyDistinctMinimums": [{"weekday": 1, "roleId": uid(2), "minimumCount": 2}],
    }
    config = Configuration.model_validate(artificial)
    assert config.shifts[0].start_time == "08:00" and config.shifts[0].end_time == "12:00"
    assert config.shifts[0].paid_minutes == 240
    assert config.coverage.daily_distinct_minimums[0].minimum_count == 2


@pytest.mark.parametrize(("path", "value"), [
    (("roleBindings", "extraRoleIds"), [uid(55)]),
    (("staff", 0, "roleIds"), [uid(55)]),
    (("shifts", 0, "endTime"), "07:30"),
    (("shifts", 0, "endTime"), "11:00"),
    (("shifts", 0, "paidMinutes"), -1),
    (("shifts", 0, "paidMinutes"), 180),
    (("shifts", 0, "paidMinutes"), 180.5),
    (("calendar", "timezone"), "Mars/Olympus"),
    (("coverage", "slots", 0, "minimumFullTime"), 4),
    (("workspaceId",), uid(98)),
    (("dailyRules",), {}),
    (("mode",), "HOURS_TARGET"),
    (("period", "closedDates"), ["2026-12-11"]),
    (("fixedAssignments",), [{"templateId": uid(20), "date": "2026-11-02", "weekday": 1,
        "shiftId": uid(1), "roleId": uid(2), "staffId": uid(4), "allowSubstitution": True}]),
])
def test_reject_invalid_configuration(artificial, path, value):
    parent = artificial
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = value
    with pytest.raises(ValidationError):
        Configuration.model_validate(artificial)


def test_reject_role_open_outside_business(artificial):
    artificial["roles"][0]["weeklyOpen"][0]["weekday"] = 6
    with pytest.raises(ValidationError):
        Configuration.model_validate(artificial)


def test_reject_fixed_assignment_unavailable_pt_duplicate_overlap_and_over_limit(artificial):
    # Unavailable on that weekday/shift
    unavailable = deepcopy(artificial)
    unavailable["staff"][0]["availableWeekly"] = []
    unavailable["fixedAssignments"] = [{
        "templateId": uid(20), "weekday": 1, "shiftId": uid(1),
        "roleId": uid(2), "staffId": uid(4), "allowSubstitution": True,
    }]
    with pytest.raises(ValidationError) as exc:
        Configuration.model_validate(unavailable)
    assert exc.value.errors()[0]["ctx"]["staffId"] == uid(4)
    assert exc.value.errors()[0]["ctx"]["shiftId"] == uid(1)

    # PT staff cannot hold fixed assignment
    pt = deepcopy(artificial)
    pt["staff"][0]["employmentType"] = "PT"
    pt["fixedAssignments"] = unavailable["fixedAssignments"]
    with pytest.raises(ValidationError):
        Configuration.model_validate(pt)

    # Duplicate fixed assignment on same staff/weekday/shift
    dup = deepcopy(artificial)
    dup["staff"][0]["roleIds"].append(uid(3))
    dup["fixedAssignments"] = [
        {"templateId": uid(20), "weekday": 1, "shiftId": uid(1), "roleId": uid(2), "staffId": uid(4), "allowSubstitution": True},
        {"templateId": uid(21), "weekday": 1, "shiftId": uid(1), "roleId": uid(3), "staffId": uid(4), "allowSubstitution": True},
    ]
    with pytest.raises(ValidationError):
        Configuration.model_validate(dup)

    # Overlapping fixed shifts for same staff on same weekday
    overlap = deepcopy(artificial)
    overlap["shifts"].append({"shiftId": uid(6), "name": "重疊班", "startTime": "11:00", "endTime": "15:00", "paidMinutes": 240})
    overlap["calendar"]["weeklyOpen"] = [{"weekday": 1, "shiftIds": [uid(1), uid(6)]}]
    for role in overlap["roles"]:
        role["weeklyOpen"] = [{"weekday": 1, "shiftIds": [uid(1), uid(6)]}]
    overlap["staff"][0]["availableWeekly"] = [{"weekday": 1, "shiftIds": [uid(1), uid(6)]}]
    overlap["coverage"]["slots"].append({**deepcopy(overlap["coverage"]["slots"][0]), "shiftId": uid(6)})
    overlap["fixedAssignments"] = [
        {"templateId": uid(20), "weekday": 1, "shiftId": uid(1), "roleId": uid(2), "staffId": uid(4), "allowSubstitution": True},
        {"templateId": uid(21), "weekday": 1, "shiftId": uid(6), "roleId": uid(2), "staffId": uid(4), "allowSubstitution": True},
    ]
    with pytest.raises(ValidationError):
        Configuration.model_validate(overlap)

    # Fixed count exceeding role maximum
    over = deepcopy(artificial)
    second_staff = {**deepcopy(over["staff"][0]), "staffId": uid(5), "name": "人工乙", "roleIds": [uid(3)]}
    over["staff"][0]["roleIds"] = [uid(3)]
    over["staff"].append(second_staff)
    over["fixedAssignments"] = [
        {"templateId": uid(20), "weekday": 1, "shiftId": uid(1), "roleId": uid(3), "staffId": uid(4), "allowSubstitution": False},
        {"templateId": uid(21), "weekday": 1, "shiftId": uid(1), "roleId": uid(3), "staffId": uid(5), "allowSubstitution": False},
    ]
    with pytest.raises(ValidationError):
        Configuration.model_validate(over)


def test_reject_coverage_gaps_and_inconsistent_shared_bounds(artificial):
    missing_slot = deepcopy(artificial)
    missing_slot["coverage"]["slots"] = []
    with pytest.raises(ValidationError):
        Configuration.model_validate(missing_slot)

    under_max = deepcopy(artificial)
    under_max["coverage"]["slots"][0]["minimumFullTime"] = 2
    under_max["coverage"]["slots"][0]["roleRequirements"][0]["maximumCount"] = 0
    under_max["coverage"]["slots"][0]["roleRequirements"][1]["maximumCount"] = 1
    with pytest.raises(ValidationError):
        Configuration.model_validate(under_max)


def test_reject_invalid_requests_and_pattern_mapping(artificial):
    on_closure = deepcopy(artificial)
    on_closure["period"]["closedDates"] = ["2026-11-02"]
    on_closure["requests"] = [{"staffId": uid(4), "submissionState": "SUBMITTED",
                               "days": [{"date": "2026-11-02", "kind": "FULL_OFF", "offShiftIds": []}]}]
    with pytest.raises(ValidationError):
        Configuration.model_validate(on_closure)

    full_with_shifts = deepcopy(artificial)
    full_with_shifts["requests"] = [{"staffId": uid(4), "submissionState": "SUBMITTED",
                                     "days": [{"date": "2026-11-02", "kind": "FULL_OFF", "offShiftIds": [uid(1)]}]}]
    with pytest.raises(ValidationError):
        Configuration.model_validate(full_with_shifts)

    overlap_pattern = deepcopy(artificial)
    overlap_pattern["comfortPolicy"]["patternMapping"]["early"] = [[uid(1)]]
    with pytest.raises(ValidationError):
        Configuration.model_validate(overlap_pattern)

    combo_not_in_late = deepcopy(artificial)
    combo_not_in_late["shifts"].append({"shiftId": uid(6), "name": "晚班", "startTime": "18:00", "endTime": "21:00", "paidMinutes": 180})
    combo_not_in_late["comfortPolicy"]["patternMapping"]["combination"] = [uid(1), uid(6)]
    with pytest.raises(ValidationError):
        Configuration.model_validate(combo_not_in_late)
