"""Atomic admission, dispatch reservations and leases shared by both stores."""
from datetime import UTC, datetime, timedelta
import json
from zoneinfo import ZoneInfo

from .storage_common import Conflict, encoded

TAIPEI = ZoneInfo("Asia/Taipei")


def instant(value):
    return datetime.fromisoformat(value) if isinstance(value, str) else value


class QuotaMixin:
    postgres = False

    def _write_quota(self, operation):
        if self.postgres:
            return self._run_write(operation)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            return operation(db)

    def _sql(self, db, sql, *args):
        if self.postgres:
            return db.execute(sql.replace("?", "%s"), args)
        return db.execute(sql, tuple(v.isoformat() if isinstance(v, datetime) else v for v in args))

    def _lock_dispatch(self, db):
        suffix = " FOR UPDATE" if self.postgres else ""
        return db.execute("SELECT * FROM solver_dispatch_state WHERE singleton_id=1" + suffix).fetchone()

    def _check_quota(self, db, scope, cfg):
        if cfg is None:
            return
        self._lock_dispatch(db)
        now = datetime.now(UTC)
        day = now.astimezone(TAIPEI).replace(hour=0, minute=0, second=0, microsecond=0)
        for start, limit in ((now - timedelta(days=1), cfg.max_runs_per_workspace_day),
                             (day.replace(day=1), cfg.max_runs_per_workspace_month)):
            count = self._sql(db, """SELECT COUNT(*) AS n FROM runs
                WHERE workspace_id=? AND created_at>=? AND job_state!='INTERRUPTED'
                AND (outcome IS NULL OR outcome!='INTERNAL_ERROR')""",
                scope, start.astimezone(UTC)).fetchone()["n"]
            if count >= limit:
                raise Conflict("QUOTA_EXCEEDED")
        total = self._sql(db, "SELECT COUNT(*) AS n FROM runs WHERE created_at>=?",
                          day.astimezone(UTC)).fetchone()["n"]
        if total >= cfg.global_max_auth_runs_per_day:
            raise Conflict("SYSTEM_DAILY_QUOTA_REACHED")

    def reserve_guest_quota(self, limit, request_digest=None):
        now = datetime.now(UTC)
        day = now.astimezone(TAIPEI).date().isoformat()

        def reserve(db):
            if request_digest:
                self._sql(db, "DELETE FROM guest_request_claims WHERE expires_at<=?", now)
                claimed = self._sql(db, """INSERT INTO guest_request_claims VALUES (?,?)
                    ON CONFLICT(request_digest) DO NOTHING""", request_digest, now + timedelta(days=1))
                if not claimed.rowcount:
                    raise Conflict("GUEST_REQUEST_ALREADY_SUBMITTED")
            result = self._sql(db, """INSERT INTO daily_usage_counters VALUES (?,1,?)
                ON CONFLICT(day_taipei) DO UPDATE SET guest_runs=daily_usage_counters.guest_runs+1,
                updated_at=excluded.updated_at WHERE daily_usage_counters.guest_runs<?""", day, now, limit)
            if not result.rowcount and request_digest:
                self._sql(db, "DELETE FROM guest_request_claims WHERE request_digest=?", request_digest)
            return day if result.rowcount else None
        return self._write_quota(reserve)

    def release_guest_quota(self, day):
        self._write_quota(lambda db: self._sql(db, """UPDATE daily_usage_counters
            SET guest_runs=guest_runs-1, updated_at=? WHERE day_taipei=? AND guest_runs>0""",
            datetime.now(UTC), day))

    def reserve_dispatch(self, limit, repair=False):
        def reserve(db):
            state = self._lock_dispatch(db)
            now = datetime.now(UTC)
            last = state["last_dispatched_at"]
            age = (now - instant(last)).total_seconds() if last else float("inf")
            pending = state["inflight_dispatches"] if age < 30 else 0
            active = db.execute("SELECT COUNT(*) AS n FROM runs WHERE job_state='RUNNING'").fetchone()["n"]
            if active + pending >= limit or (repair and age < 15):
                return False
            if not db.execute("SELECT 1 FROM runs WHERE job_state='QUEUED' LIMIT 1").fetchone():
                return False
            self._sql(db, "UPDATE solver_dispatch_state SET last_dispatched_at=?, inflight_dispatches=?",
                      now, pending + 1)
            return True
        return self._write_quota(reserve)

    def release_dispatch(self):
        self._write_quota(lambda db: db.execute("""UPDATE solver_dispatch_state
            SET inflight_dispatches=inflight_dispatches-1 WHERE inflight_dispatches>0"""))

    def touch_run_heartbeat(self, scope, run_id):
        return self._write_quota(lambda db: self._sql(db, """UPDATE runs SET heartbeat_at=?
            WHERE workspace_id=? AND id=? AND job_state='RUNNING'""",
            datetime.now(UTC), scope, str(run_id)).rowcount)

    def reclaim_stale_running_runs(self, grace_seconds=60):
        def reclaim(db):
            suffix = " FOR UPDATE SKIP LOCKED" if self.postgres else ""
            rows = db.execute("""SELECT id, budget_ms, progress_json,
                COALESCE(heartbeat_at, started_at, created_at) AS beat FROM runs
                WHERE job_state='RUNNING'""" + suffix).fetchall()
            now = datetime.now(UTC)
            expired = 0
            for row in rows:
                if (now - instant(row["beat"])).total_seconds() <= grace_seconds + row["budget_ms"]/1000:
                    continue
                progress = json.loads(row["progress_json"])
                progress.update(phase="FAILED", stopReason="WORKER_LEASE_EXPIRED")
                error = {"code": "WORKER_LEASE_EXPIRED", "message": "求解工作逾時，請重新排班", "details": []}
                expired += self._sql(db, """UPDATE runs SET job_state='FAILED', outcome='INTERNAL_ERROR',
                    progress_json=?, error_json=?, finished_at=? WHERE id=? AND job_state='RUNNING'""",
                    encoded(progress), encoded(error), now, row["id"]).rowcount
            return expired
        return self._write_quota(reclaim)
