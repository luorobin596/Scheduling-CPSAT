from tests.conftest import uid

import pytest
from pydantic import ValidationError

from scheduling.contracts import Configuration


def test_shared_three_includes_role_minimum(artificial):
    config = Configuration.model_validate(artificial)
    assert config.coverage.slots[0].target_count == 3
    assert config.coverage.slots[0].role_requirements[1].minimum_count == 1
    assert config.model_dump(mode="json", by_alias=True) == artificial


@pytest.mark.parametrize(("path", "value"), [
    (("roleBindings", "extraRoleIds"), [uid(55)]),
    (("staff", 0, "roleIds"), [uid(55)]),
    (("shifts", 0, "endTime"), "07:30"),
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
