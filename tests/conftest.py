from copy import deepcopy
import pytest
def uid(i):
    return f"00000000-0000-4000-8000-{i:012d}"


@pytest.fixture
def artificial():
    shift, primary, second, person = map(uid, range(1, 5))
    weekly = [{"weekday": 1, "shiftIds": [shift]}]
    config = {
        "schemaVersion": 1, "calendar": {"timezone": "Asia/Taipei", "closedWeekdays": [], "weeklyOpen": weekly},
        "shifts": [{"shiftId": shift, "name": "人工早班", "startTime": "08:00", "endTime": "12:00", "paidMinutes": 181}],
        "roles": [{"roleId": r, "name": f"人工職務{i}", "weeklyOpen": weekly} for i, r in enumerate((primary, second))],
        "coverage": {"countingMode": "SHARED", "slots": [{"weekday": 1, "shiftId": shift, "targetCount": 3,
            "minimumFullTime": 1, "maximumCount": 3, "roleRequirements": [
                {"roleId": primary, "minimumCount": 0, "maximumCount": 3},
                {"roleId": second, "minimumCount": 1, "maximumCount": 1}]}], "dailyDistinctMinimums": []},
        "staff": [{"staffId": person, "employeeNumber": None, "employmentType": "FT", "name": "人工甲",
            "roleIds": [primary], "availableWeekly": weekly}],
        "fixedAssignments": [], "requests": [], "period": {"month": "2026-11", "closedDates": []},
        "mode": "COMFORT", "roleBindings": {"extraRoleIds": [primary], "specialPairRoleId": primary},
        "comfortPolicy": {"applicableWeekdays": [1], "acTarget": 1, "otherLateTarget": 2, "earlyTarget": 2,
            "patternMapping": {"late": [[shift]], "early": [], "combination": [], "other": []}},
        "presentation": {"roleTextColors": {}, "sourceColors": {}},
    }
    return deepcopy(config)
