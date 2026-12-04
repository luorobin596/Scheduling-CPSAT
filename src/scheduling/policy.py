"""Fixed version-1 comfort policy defaults and presentation source colors."""

from copy import deepcopy
from typing import Any

POLICY_VERSION = "comfort-v1"

DEFAULT_SOURCE_COLORS = {
    "personal": "#cfe2f3",
    "systemRest": "#d9ead3",
    "extra": "#d9ead3",
    "roleClosure": "#f4cccc",
    "clinicClosure": "#d9d9d9",
}


def default_presentation() -> dict:
    return {"roleTextColors": {}, "sourceColors": dict(DEFAULT_SOURCE_COLORS)}


def effective_policy(config: Any) -> dict:
    data = config.model_dump(by_alias=True, mode="json") if hasattr(config, "model_dump") else config
    extra_roles = data["roleBindings"].get("extraRoleIds")
    if extra_roles is None:
        extra_roles = [role["roleId"] for role in data["roles"]]
    return {
        "policyVersion": POLICY_VERSION,
        "dailyRules": {"maxShifts": 2, "capacityMinutes": 480, "halfDayLeaveMinutes": 240},
        "systemRestPolicy": {"wholeDayMinutes": 480},
        "extraPolicy": {"roleIds": list(extra_roles)},
        "specialDayPolicy": {"weekday": 6, "roleId": data["roleBindings"]["specialPairRoleId"]},
        "weeklyTargets": deepcopy(data["comfortPolicy"]),
    }
