import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from .contracts import Configuration

LOCAL_WORKSPACE = str(UUID("d82717a7-af7c-456d-92d3-105747a54145"))


class Conflict(ValueError):
    pass


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(encoded(value).encode()).hexdigest()


def effective_policy(config):
    return {
        "policyVersion": "comfort-v1",
        "dailyRules": {"maxShifts": 2, "capacityMinutes": 480, "halfDayLeaveMinutes": 240},
        "systemRestPolicy": {"wholeDayMinutes": 480},
        "extraPolicy": {"roleIds": config["roleBindings"]["extraRoleIds"]},
        "specialDayPolicy": {"weekday": 6, "roleId": config["roleBindings"]["specialPairRoleId"]},
        "weeklyTargets": config["comfortPolicy"],
    }


class Repository:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            if db.execute("SELECT json_valid('{}')").fetchone()[0] != 1:
                raise RuntimeError("SQLite JSON required")
            db.executescript(Path(__file__).with_name("schema.sql").read_text())
            db.execute("INSERT OR IGNORE INTO workspaces VALUES (?,?,?)",
                       (LOCAL_WORKSPACE, "LOCAL", datetime.now(UTC).isoformat()))

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            if not db.execute("PRAGMA foreign_keys").fetchone()[0]:
                raise RuntimeError("SQLite foreign keys required")
            yield db

    def workspace(self):
        return LOCAL_WORKSPACE

    def read(self, scope, month):
        with self.connect() as db:
            row = db.execute("""
                SELECT v.id, v.content_json FROM configuration_heads h
                JOIN configuration_versions v ON (h.workspace_id,h.month,h.configuration_id)=(v.workspace_id,v.month,v.id)
                WHERE h.workspace_id=? AND h.month=?""", (scope, month)).fetchone()
        if row:
            return {"configurationId": row["id"], **json.loads(row["content_json"])}
        return None

    def save(self, scope, model: Configuration, base, key):
        config = model.model_dump(mode="json", by_alias=True)
        request_hash = digest([base, config])
        month = config["period"]["month"]
        now = datetime.now(UTC).isoformat()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            replay = db.execute("""SELECT request_hash,response_json FROM idempotency_requests
                WHERE workspace_id=? AND operation='configuration' AND request_key=?""", (scope, key)).fetchone()
            if replay:
                if replay["request_hash"] != request_hash:
                    raise Conflict("IDEMPOTENCY_CONFLICT")
                return json.loads(replay["response_json"])
            head = db.execute("SELECT configuration_id FROM configuration_heads WHERE workspace_id=? AND month=?",
                              (scope, month)).fetchone()
            if (head[0] if head else None) != base:
                raise Conflict("CONFIGURATION_CONFLICT")
            self.allocate_staff(db, scope, config["staff"], now)
            version = str(uuid4())
            snapshot = {"configuration": config, "effectivePolicy": effective_policy(config)}
            db.execute("INSERT INTO configuration_versions VALUES (?,?,?,?,?,?,?,?)",
                       (version, scope, month, 1, "comfort-v1", encoded(snapshot), digest(snapshot), now))
            db.execute("""INSERT INTO configuration_heads VALUES (?,?,?) ON CONFLICT(workspace_id,month)
                          DO UPDATE SET configuration_id=excluded.configuration_id""", (scope, month, version))
            response = {"configurationId": version, **snapshot}
            db.execute("INSERT INTO idempotency_requests VALUES (?,'configuration',?,?,200,?,?)",
                       (scope, key, request_hash, encoded(response), now))
            return response

    @staticmethod
    def allocate_staff(db, scope, staff, now):
        next_number = db.execute("SELECT coalesce(max(employee_number),0)+1 FROM staff_registry WHERE workspace_id=?",
                                 (scope,)).fetchone()[0]
        for person in staff:
            staff_id = person["staffId"]
            row = db.execute("SELECT workspace_id,employee_number FROM staff_registry WHERE staff_id=?",
                             (staff_id,)).fetchone()
            if row:
                if row["workspace_id"] != scope or person["employeeNumber"] not in (None, row["employee_number"]):
                    raise Conflict("STAFF_IDENTITY_CONFLICT")
                person["employeeNumber"] = row["employee_number"]
            else:
                if person["employeeNumber"] is not None:
                    raise Conflict("STAFF_IDENTITY_CONFLICT")
                db.execute("INSERT INTO staff_registry VALUES (?,?,?,?)", (staff_id, scope, next_number, now))
                person["employeeNumber"] = next_number
                next_number += 1
