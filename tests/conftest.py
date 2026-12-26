from copy import deepcopy
import pytest


def pytest_collection_modifyitems(items):
    # Playwright sync fixtures start a session-scoped event loop in the main thread;
    # run non-browser tests (some using asyncio.run()) first while preserving relative order.
    items.sort(key=lambda item: 1 if "browser" in item.path.parts else 0)


def uid(i):
    return f"00000000-0000-4000-8000-{i:012d}"


def make_month_config(
    artificial,
    *,
    month: str,
    open_weekdays: list[int],
    applicable_weekdays: list[int],
    closed_dates: list[str] | tuple[str, ...] = (),
    shift_ids: list[str] | None = None,
    paid_minutes: int = 240,
    ac_target: int = 1,
    other_late_target: int = 2,
    early_target: int = 2,
):
    cfg = deepcopy(artificial)
    sids = list(shift_ids or [uid(1), uid(6), uid(7)])
    times = [("08:00", "12:00"), ("13:00", "17:00"), ("17:30", "21:30")]
    cfg["shifts"] = [
        {
            "shiftId": sid,
            "name": f"人工班{idx}",
            "startTime": times[idx][0],
            "endTime": times[idx][1],
            "paidMinutes": paid_minutes,
        }
        for idx, sid in enumerate(sids)
    ]
    weekly = [{"weekday": wd, "shiftIds": list(sids)} for wd in open_weekdays]
    closed_weekdays = [wd for wd in range(7) if wd not in open_weekdays]
    cfg["calendar"] = {"timezone": "Asia/Taipei", "closedWeekdays": closed_weekdays, "weeklyOpen": weekly}
    r1, r2 = uid(2), uid(3)
    cfg["roles"] = [
        {"roleId": r1, "name": "人工職務0", "weeklyOpen": deepcopy(weekly)},
        {"roleId": r2, "name": "人工職務1", "weeklyOpen": deepcopy(weekly)},
    ]
    cfg["coverage"] = {
        "countingMode": "SHARED",
        "slots": [
            {
                "weekday": wd,
                "shiftId": sid,
                "targetCount": 3,
                "minimumFullTime": 1,
                "maximumCount": 3,
                "roleRequirements": [
                    {"roleId": r1, "minimumCount": 0, "maximumCount": 3},
                    {"roleId": r2, "minimumCount": 1, "maximumCount": 1},
                ],
            }
            for wd in open_weekdays
            for sid in sids
        ],
        "dailyDistinctMinimums": [],
    }
    cfg["staff"] = [
        {
            "staffId": uid(4),
            "employeeNumber": None,
            "employmentType": "FT",
            "name": "人工甲",
            "roleIds": [r1, r2],
            "availableWeekly": deepcopy(weekly),
        }
    ]
    cfg["period"] = {"month": month, "closedDates": list(closed_dates)}
    cfg["comfortPolicy"] = {
        "applicableWeekdays": list(applicable_weekdays),
        "acTarget": ac_target,
        "otherLateTarget": other_late_target,
        "earlyTarget": early_target,
        "patternMapping": {
            "late": [[sids[0], sids[-1]]] if len(sids) >= 2 else [[sids[0]]],
            "early": [[sids[0], sids[1]]] if len(sids) >= 3 else [],
            "combination": [sids[0], sids[-1]] if len(sids) >= 2 else [],
            "other": [],
        },
    }
    return cfg


@pytest.fixture
def artificial():
    shift, primary, second, person = map(uid, range(1, 5))
    weekly = [{"weekday": 1, "shiftIds": [shift]}]
    config = {
        "schemaVersion": 1, "calendar": {"timezone": "Asia/Taipei", "closedWeekdays": [], "weeklyOpen": weekly},
        "shifts": [{"shiftId": shift, "name": "人工早班", "startTime": "08:00", "endTime": "12:00", "paidMinutes": 240}],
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


def bind_session_for_workspace(db_path, workspace_id: str | None = None, *, email: str = "test.admin@clinic.tw") -> str:
    """Create a real SQLite auth_sessions row bound to the target workspace and return the raw cookie token."""
    from datetime import UTC, datetime, timedelta
    import secrets
    from uuid import uuid4

    from scheduling.auth import hash_session_token
    from scheduling.repository import LOCAL_WORKSPACE, Repository

    repo = Repository(db_path)
    scope = workspace_id or LOCAL_WORKSPACE
    now_dt = datetime.now(UTC)
    now = now_dt.isoformat()
    expires_at = (now_dt + timedelta(days=7)).isoformat()
    raw_token = secrets.token_urlsafe(32)
    token_hash = hash_session_token(raw_token)

    with repo.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT id FROM users WHERE workspace_id=?", (scope,)).fetchone()
        if existing is None:
            user_id = str(uuid4())
            db.execute(
                """INSERT INTO users(id, google_sub, email, name, picture_url, workspace_id, created_at, updated_at)
                VALUES (?,?,?,?,?,?,?,?)""",
                (user_id, f"test-sub-{scope}", email, "測試管理者", None, scope, now, now),
            )
        else:
            user_id = existing["id"]
        db.execute(
            """INSERT INTO auth_sessions(id, token_hash, user_id, workspace_id, created_at, expires_at, revoked_at)
            VALUES (?,?,?,?,?,?,NULL)""",
            (str(uuid4()), token_hash, user_id, scope, now, expires_at),
        )
    return raw_token


from contextlib import contextmanager as _contextmanager


@_contextmanager
def authenticated_client(app, *, workspace_id: str | None = None):
    """Yield a FastAPI TestClient authenticated via a real SQLite session cookie for the target workspace."""
    from fastapi.testclient import TestClient
    from scheduling.auth import SESSION_COOKIE_NAME

    with TestClient(app) as client:
        token = bind_session_for_workspace(app.state.repository.path, workspace_id=workspace_id)
        client.cookies.set(SESSION_COOKIE_NAME, token)
        client.headers["Origin"] = "http://testserver"
        yield client


