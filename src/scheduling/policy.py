"""Fixed version-1 comfort policy defaults and presentation source colors."""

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


def effective_policy(config: dict) -> dict:
    return {
        "policyVersion": POLICY_VERSION,
        "dailyRules": {"maxShifts": 2, "capacityMinutes": 480, "halfDayLeaveMinutes": 240},
        "systemRestPolicy": {"wholeDayMinutes": 480},
        "extraPolicy": {"roleIds": config["roleBindings"]["extraRoleIds"]},
        "specialDayPolicy": {"weekday": 6, "roleId": config["roleBindings"]["specialPairRoleId"]},
        "weeklyTargets": config["comfortPolicy"],
    }
