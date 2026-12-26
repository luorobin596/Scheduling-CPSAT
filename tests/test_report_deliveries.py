"""TDD acceptance tests for 2.2 persist-report-deliveries (T20-23 storage, API-REQ-003/004/005/012)."""

from __future__ import annotations

from datetime import UTC, datetime
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from uuid import uuid4

import pytest

from scheduling.contracts import Configuration
from scheduling.policy import POLICY_VERSION, effective_policy
from scheduling.repository import MIGRATIONS, Conflict, NotFound, Repository, digest, encoded
from tests.test_run_versions import _make_backfill_month_config, _solve_for_saved


def _publish_run(repo: Repository, scope: str, saved_cfg: dict, *, key: str, seed: int) -> dict:
    solved = _solve_for_saved(saved_cfg, seed=seed)
    run = repo.create_run(scope, configuration_id=saved_cfg["configurationId"], key=key, seed=seed, budget_ms=8000)
    repo.save_normal_checkpoint(scope, run["runId"], solved.month_input, solved.normal_snapshot)
    return repo.publish_final_result(
        scope,
        run["runId"],
        solved.month_input,
        solved.normal_snapshot,
        solved.final_snapshot,
    )


# ---------------------------------------------------------------------------
# Task 1.1: Migration v3 on existing v1+v2 DB & fresh DB + report uniqueness
# ---------------------------------------------------------------------------


def test_migrate_existing_v2_database_to_v3_and_create_unique_reports(tmp_path):
    path = tmp_path / "legacy_v2.sqlite3"
    sched_dir = Path(__file__).resolve().parents[1] / "src" / "scheduling"
    v1_sql = (sched_dir / "schema.sql").read_text(encoding="utf-8")
    v2_sql = (sched_dir / "schema_v2.sql").read_text(encoding="utf-8")
    scope = "d82717a7-af7c-456d-92d3-105747a54145"
    now = datetime.now(UTC).isoformat()

    raw_cfg = _make_backfill_month_config()
    for idx, person in enumerate(raw_cfg["staff"], start=1):
        person["employeeNumber"] = idx
    cfg_snapshot = {"configuration": raw_cfg, "effectivePolicy": effective_policy(raw_cfg)}
    cfg_id = str(uuid4())
    run_id = str(uuid4())
    result_id = str(uuid4())

    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(v1_sql)
        db.executescript(v2_sql)
        db.execute("INSERT INTO workspaces VALUES (?,?,?)", (scope, "LOCAL", now))
        for person in raw_cfg["staff"]:
            db.execute("INSERT INTO staff_registry VALUES (?,?,?,?)", (person["staffId"], scope, person["employeeNumber"], now))
        db.execute(
            "INSERT INTO configuration_versions VALUES (?,?,?,?,?,?,?,?)",
            (cfg_id, scope, "2026-11", 1, POLICY_VERSION, encoded(cfg_snapshot), digest(cfg_snapshot), now),
        )
        db.execute("INSERT INTO configuration_heads VALUES (?,?,?)", (scope, "2026-11", cfg_id))
        db.execute(
            "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                run_id, scope, cfg_id, "2026-11", "COMFORT",
                encoded({"configuration": raw_cfg}), "ih", 7, 5000,
                "COMPLETED", "SOLVED", encoded({"phase": "COMPLETED"}),
                now, now, now, None,
            ),
        )
        db.execute(
            "INSERT INTO run_results VALUES (?,?,?,?,?,?,?,?,?,?)",
            (result_id, scope, run_id, encoded({"ok": 1}), encoded({"ok": 2}), encoded({"ok": True}), "nh", "fh", now, now),
        )
        assert db.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall() == [(1,), (2,)]

    # Reopen with Repository to apply migration v3 while preserving v1+v2 data
    repo = Repository(path)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall() == [
            (v,) for v, _ in MIGRATIONS
        ]
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"reports", "deliveries"} <= tables

    assert repo.read(scope, "2026-11")["configurationId"] == cfg_id
    existing_run = repo.get_run(scope, run_id)
    assert existing_run is not None
    assert existing_run["resultId"] == result_id

    # Create report-1 with fixed stats data and PENDING HTML/PDF states
    report_data = {"month": "2026-11", "versionLabel": "v1", "totalStaff": 4}
    rep_v1 = repo.create_report(scope, result_id=result_id, data=report_data, template_version="report-1")
    assert rep_v1["resultId"] == result_id
    assert rep_v1["runId"] == run_id
    assert rep_v1["configurationId"] == cfg_id
    assert rep_v1["month"] == "2026-11"
    assert rep_v1["templateVersion"] == "report-1"
    assert rep_v1["data"] == report_data
    assert rep_v1["dataState"] == "READY"
    assert rep_v1["htmlState"] == "PENDING"
    assert rep_v1["pdfState"] == "PENDING"
    assert rep_v1["hasHtml"] is False
    assert rep_v1["hasPdf"] is False

    # Same (result_id, template_version) rejected by unique constraint
    with pytest.raises(Conflict, match="REPORT_ALREADY_EXISTS"):
        repo.create_report(scope, result_id=result_id, data=report_data, template_version="report-1")

    # Different template_version on same result succeeds as separate report
    rep_v2_tpl = repo.create_report(scope, result_id=result_id, data=report_data, template_version="report-2")
    assert rep_v2_tpl["reportId"] != rep_v1["reportId"]
    assert len(repo.list_reports_for_result(scope, result_id)) == 2


def test_reports_and_deliveries_db_constraints_and_unfinalized_result_rejection(tmp_path):
    path = tmp_path / "constraints_v3.sqlite3"
    repo = Repository(path)
    scope_a = repo.workspace()
    scope_b = str(uuid4())
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO workspaces VALUES (?,'LOCAL','2026-11-01T00:00:00Z')", (scope_b,))

    cfg = repo.save(scope_a, Configuration.model_validate(_make_backfill_month_config()), None, "c1")
    solved = _solve_for_saved(cfg, seed=11)

    # Checkpoint-only (unfinalized) result cannot have a report created for it
    run_cp = repo.create_run(scope_a, configuration_id=cfg["configurationId"], key="r-cp", seed=11, budget_ms=8000)
    cp = repo.save_normal_checkpoint(scope_a, run_cp["runId"], solved.month_input, solved.normal_snapshot)
    with pytest.raises(Conflict, match="RESULT_NOT_FINALIZED"):
        repo.create_report(scope_a, result_id=cp["resultId"], data={"month": "2026-11"})

    # Finalized result allows report creation
    pub = repo.publish_final_result(
        scope_a, run_cp["runId"], solved.month_input, solved.normal_snapshot, solved.final_snapshot
    )
    rep = repo.create_report(scope_a, result_id=pub["resultId"], data={"month": "2026-11"})

    now = datetime.now(UTC).isoformat()
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys=ON")

        # Cross-workspace FK on reports rejected
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                """INSERT INTO reports(
                    id, workspace_id, result_id, template_version,
                    data_state, html_state, pdf_state, error_json, created_at,
                    data_json, html, pdf_bytes
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (str(uuid4()), scope_b, pub["resultId"], "report-x", "READY", "PENDING", "PENDING", None, now, "{}", None, None),
            )

        # html_state='READY' with html=NULL or empty string rejected; non-READY with non-NULL html rejected
        for bad_state, bad_html in (("READY", None), ("READY", ""), ("PENDING", "<html>stale</html>")):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(
                    """INSERT INTO reports(
                        id, workspace_id, result_id, template_version,
                        data_state, html_state, pdf_state, error_json, created_at,
                        data_json, html, pdf_bytes
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (str(uuid4()), scope_a, pub["resultId"], f"r-h-{bad_state}-{bad_html}", "READY", bad_state, "PENDING", None, now, "{}", bad_html, None),
                )

        # pdf_state='READY' with NULL/empty/non-BLOB rejected; non-READY with non-NULL pdf rejected
        for bad_state, bad_pdf in (("READY", None), ("READY", b""), ("READY", "not-a-blob"), ("FAILED", b"partial")):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(
                    """INSERT INTO reports(
                        id, workspace_id, result_id, template_version,
                        data_state, html_state, pdf_state, error_json, created_at,
                        data_json, html, pdf_bytes
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (str(uuid4()), scope_a, pub["resultId"], f"r-p-{bad_state}-{type(bad_pdf).__name__}", "READY", "PENDING", bad_state, None, now, "{}", None, bad_pdf),
                )

        # error_json rejected when no artifact state is FAILED
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                """INSERT INTO reports(
                    id, workspace_id, result_id, template_version,
                    data_state, html_state, pdf_state, error_json, created_at,
                    data_json, html, pdf_bytes
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (str(uuid4()), scope_a, pub["resultId"], "r-bad-err", "READY", "PENDING", "PENDING", '{"html":{"code":"X"}}', now, "{}", None, None),
            )

        # Cross-workspace FK on deliveries rejected
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO deliveries(id, workspace_id, report_id, recipient, state, error_json, created_at, sent_at) VALUES (?,?,?,?,?,?,?,?)",
                (str(uuid4()), scope_b, rep["reportId"], "a@example.com", "QUEUED", None, now, None),
            )

        # Delivery state/timestamp/error CHECK constraints
        for bad_state, bad_err, bad_sent in (
            ("SENT", None, None),
            ("SENT", '{"code":"E"}', now),
            ("QUEUED", None, now),
            ("QUEUED", '{"code":"E"}', None),
            ("SENDING", '{"code":"E"}', None),
            ("FAILED", '{"code":"E"}', now),
            ("UNKNOWN", '{"code":"E"}', now),
        ):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(
                    "INSERT INTO deliveries(id, workspace_id, report_id, recipient, state, error_json, created_at, sent_at) VALUES (?,?,?,?,?,?,?,?)",
                    (str(uuid4()), scope_a, rep["reportId"], "a@example.com", bad_state, bad_err, now, bad_sent),
                )

        # ON DELETE RESTRICT prevents deleting referenced run_results and reports
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM run_results WHERE id=?", (pub["resultId"],))
        db.execute(
            "INSERT INTO deliveries(id, workspace_id, report_id, recipient, state, error_json, created_at, sent_at) VALUES (?,?,?,?,?,?,?,?)",
            (str(uuid4()), scope_a, rep["reportId"], "a@example.com", "QUEUED", None, now, None),
        )
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM reports WHERE id=?", (rep["reportId"],))


# ---------------------------------------------------------------------------
# Task 1.2: Two month versions HTML/PDF byte fidelity, restart & isolation
# ---------------------------------------------------------------------------


def test_two_month_versions_distinct_html_pdf_roundtrip_restart_and_scope_guards(tmp_path):
    path = tmp_path / "two_reports.sqlite3"
    repo = Repository(path)
    scope_a = repo.workspace()
    scope_b = str(uuid4())
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO workspaces VALUES (?,'LOCAL','2026-11-01T00:00:00Z')", (scope_b,))

    cfg_1 = repo.save(
        scope_a, Configuration.model_validate(_make_backfill_month_config(staff1_leave_dates=["2026-11-02"])), None, "c1"
    )
    cfg_2_raw = _make_backfill_month_config(staff1_leave_dates=["2026-11-09"])
    for idx, person in enumerate(cfg_2_raw["staff"], start=1):
        person["employeeNumber"] = idx
    cfg_2 = repo.save(scope_a, Configuration.model_validate(cfg_2_raw), cfg_1["configurationId"], "c2")

    pub_1 = _publish_run(repo, scope_a, cfg_1, key="r1", seed=17)
    pub_2 = _publish_run(repo, scope_a, cfg_2, key="r2", seed=42)

    html_1 = "<!doctype html><html><body><h1>2026-11 第一版班表</h1></body></html>"
    pdf_1 = b"%PDF-1.4\n%VERSION-1-BINARY-\x00\x01\xfe\xff\n%%EOF\n"
    html_2 = "<!doctype html><html><body><h1>2026-11 第二版班表</h1></body></html>"
    pdf_2 = b"%PDF-1.4\n%VERSION-2-BINARY-\x10\x20\x30\x40\n%%EOF\n"

    rep_1 = repo.create_report(scope_a, result_id=pub_1["resultId"], data={"version": 1, "seed": 17})
    repo.update_report_artifact(
        scope_a, rep_1["reportId"], artifact="html", state="READY", content=html_1, expected_result_id=pub_1["resultId"]
    )
    repo.update_report_artifact(
        scope_a, rep_1["reportId"], artifact="pdf", state="READY", content=pdf_1, expected_result_id=pub_1["resultId"]
    )

    rep_2 = repo.create_report(scope_a, result_id=pub_2["resultId"], data={"version": 2, "seed": 42})
    repo.update_report_artifact(
        scope_a, rep_2["reportId"], artifact="html", state="READY", content=html_2, expected_result_id=pub_2["resultId"]
    )
    repo.update_report_artifact(
        scope_a, rep_2["reportId"], artifact="pdf", state="READY", content=pdf_2, expected_result_id=pub_2["resultId"]
    )

    # Misattached result_id write rejected
    with pytest.raises(Conflict, match="REPORT_RESULT_MISMATCH"):
        repo.update_report_artifact(
            scope_a,
            rep_1["reportId"],
            artifact="pdf",
            state="FAILED",
            error={"code": "WRONG_VERSION"},
            expected_result_id=pub_2["resultId"],
        )

    # Finalized READY artifacts and data are immutable
    with pytest.raises(Conflict, match="REPORT_DATA_IMMUTABLE"):
        repo.update_report_artifact(scope_a, rep_1["reportId"], artifact="data", state="READY", content={"tampered": True})
    with pytest.raises(Conflict, match="REPORT_ARTIFACT_ALREADY_READY"):
        repo.update_report_artifact(scope_a, rep_1["reportId"], artifact="html", state="READY", content="<html>evil</html>")
    with pytest.raises(Conflict, match="REPORT_ARTIFACT_ALREADY_READY"):
        repo.update_report_artifact(scope_a, rep_1["reportId"], artifact="pdf", state="READY", content=b"%PDF-evil")

    # Cross-workspace read/write/create strictly rejected
    with pytest.raises(NotFound, match="RESULT_NOT_FOUND"):
        repo.create_report(scope_b, result_id=pub_1["resultId"], data={"cross": True})
    assert repo.get_report(scope_b, rep_1["reportId"]) is None
    assert repo.list_reports_for_result(scope_b, pub_1["resultId"]) == []
    with pytest.raises(NotFound, match="REPORT_NOT_FOUND"):
        repo.get_report_html(scope_b, rep_1["reportId"])
    with pytest.raises(NotFound, match="REPORT_NOT_FOUND"):
        repo.get_report_pdf(scope_b, rep_1["reportId"])
    with pytest.raises(NotFound, match="REPORT_NOT_FOUND"):
        repo.update_report_artifact(scope_b, rep_1["reportId"], artifact="html", state="FAILED")

    # Restart repository and verify byte-for-byte identity of both versions
    restarted = Repository(path)
    read_1 = restarted.get_report(scope_a, rep_1["reportId"], include_html=True, include_pdf=True)
    read_2 = restarted.get_report(scope_a, rep_2["reportId"], include_html=True, include_pdf=True)

    assert read_1["resultId"] == pub_1["resultId"]
    assert read_1["runId"] == pub_1["runId"]
    assert read_1["configurationId"] == cfg_1["configurationId"]
    assert read_1["data"] == {"version": 1, "seed": 17}
    assert read_1["html"] == html_1
    assert read_1["pdfBytes"] == pdf_1
    assert restarted.get_report_html(scope_a, rep_1["reportId"]) == html_1
    assert restarted.get_report_pdf(scope_a, rep_1["reportId"]) == pdf_1

    assert read_2["resultId"] == pub_2["resultId"]
    assert read_2["runId"] == pub_2["runId"]
    assert read_2["configurationId"] == cfg_2["configurationId"]
    assert read_2["data"] == {"version": 2, "seed": 42}
    assert read_2["html"] == html_2
    assert read_2["pdfBytes"] == pdf_2
    assert restarted.get_report_pdf(scope_a, rep_2["reportId"]) == pdf_2


# ---------------------------------------------------------------------------
# Task 2.1: Delivery intent idempotency, multiple intents & UNKNOWN state
# ---------------------------------------------------------------------------


def test_deliveries_idempotency_multiple_intents_and_unknown_state(tmp_path):
    path = tmp_path / "deliveries.sqlite3"
    repo = Repository(path)
    scope_a = repo.workspace()
    scope_b = str(uuid4())
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO workspaces VALUES (?,'LOCAL','2026-11-01T00:00:00Z')", (scope_b,))

    cfg = repo.save(scope_a, Configuration.model_validate(_make_backfill_month_config()), None, "d-cfg")
    pub = _publish_run(repo, scope_a, cfg, key="d-run", seed=11)
    rep = repo.create_report(scope_a, result_id=pub["resultId"], data={"month": "2026-11"})

    # Reject CRLF header injection or blank recipient
    with pytest.raises(ValueError):
        repo.create_delivery(scope_a, report_id=rep["reportId"], recipient="mgr@clinic.test\r\nBcc: evil@x.test", key="bad-1")
    with pytest.raises(ValueError):
        repo.create_delivery(scope_a, report_id=rep["reportId"], recipient="   ", key="bad-2")

    # Atomic rollback if idempotency_requests insert fails
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TRIGGER abort_del_idem BEFORE INSERT ON idempotency_requests "
            "WHEN NEW.operation='delivery_create' BEGIN SELECT RAISE(ABORT, 'del-idem-boom'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="del-idem-boom"):
        repo.create_delivery(scope_a, report_id=rep["reportId"], recipient="mgr@clinic.test", key="del-k1")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM deliveries").fetchone()[0] == 0
        db.execute("DROP TRIGGER abort_del_idem")

    # Create delivery intent #1
    d1 = repo.create_delivery(scope_a, report_id=rep["reportId"], recipient="mgr@clinic.test", key="del-k1")
    assert d1["reportId"] == rep["reportId"]
    assert d1["resultId"] == pub["resultId"]
    assert d1["runId"] == pub["runId"]
    assert d1["recipient"] == "mgr@clinic.test"
    assert d1["state"] == "QUEUED"
    assert d1["sentAt"] is None
    assert d1["error"] is None

    # Same key + same payload replays original record
    assert repo.create_delivery(scope_a, report_id=rep["reportId"], recipient="mgr@clinic.test", key="del-k1") == d1

    # Same key + different recipient raises IDEMPOTENCY_CONFLICT
    with pytest.raises(Conflict, match="IDEMPOTENCY_CONFLICT"):
        repo.create_delivery(scope_a, report_id=rep["reportId"], recipient="other@clinic.test", key="del-k1")

    # Transition d1: QUEUED -> SENDING -> SENT
    s1 = repo.transition_delivery_state(scope_a, d1["deliveryId"], expected_states=("QUEUED",), new_state="SENDING")
    assert s1["state"] == "SENDING"
    sent1 = repo.transition_delivery_state(scope_a, d1["deliveryId"], expected_states=("SENDING",), new_state="SENT")
    assert sent1["state"] == "SENT"
    assert sent1["sentAt"] is not None

    # Replaying create_delivery after SENT still returns original QUEUED creation receipt without duplicating row
    assert repo.create_delivery(scope_a, report_id=rep["reportId"], recipient="mgr@clinic.test", key="del-k1") == d1

    # Terminal SENT delivery cannot transition again
    with pytest.raises(Conflict, match="DELIVERY_STATE_CONFLICT"):
        repo.transition_delivery_state(scope_a, d1["deliveryId"], expected_states=("SENT",), new_state="FAILED")

    # Two additional explicit intents on the same report
    d2 = repo.create_delivery(scope_a, report_id=rep["reportId"], recipient="mgr@clinic.test", key="del-k2")
    d3 = repo.create_delivery(scope_a, report_id=rep["reportId"], recipient="backup@clinic.test", key="del-k3")
    assert len({d1["deliveryId"], d2["deliveryId"], d3["deliveryId"]}) == 3

    # Transition d2 to UNKNOWN (ambiguous SMTP outcome) — terminal, traceable, no sentAt
    repo.transition_delivery_state(scope_a, d2["deliveryId"], expected_states=("QUEUED",), new_state="SENDING")
    unk2 = repo.transition_delivery_state(
        scope_a,
        d2["deliveryId"],
        expected_states=("SENDING",),
        new_state="UNKNOWN",
        error={"code": "SMTP_RESULT_UNKNOWN", "message": "Connection reset after DATA"},
    )
    assert unk2["state"] == "UNKNOWN"
    assert unk2["sentAt"] is None
    assert unk2["error"] == {"code": "SMTP_RESULT_UNKNOWN", "message": "Connection reset after DATA"}
    with pytest.raises(Conflict, match="DELIVERY_STATE_CONFLICT"):
        repo.transition_delivery_state(scope_a, d2["deliveryId"], expected_states=("UNKNOWN",), new_state="SENDING")

    # Cross-workspace delivery operations rejected/isolated
    with pytest.raises(NotFound, match="REPORT_NOT_FOUND"):
        repo.create_delivery(scope_b, report_id=rep["reportId"], recipient="x@clinic.test", key="cross-k")
    assert repo.get_delivery(scope_b, d1["deliveryId"]) is None
    assert repo.list_deliveries(scope_b, rep["reportId"]) == []
    with pytest.raises(NotFound, match="DELIVERY_NOT_FOUND"):
        repo.transition_delivery_state(scope_b, d3["deliveryId"], expected_states=("QUEUED",), new_state="SENDING")

    # Restart and verify all 3 intents & UNKNOWN state remain traceable
    restarted = Repository(path)
    all_del = restarted.list_deliveries(scope_a, rep["reportId"])
    assert [item["deliveryId"] for item in all_del] == [d1["deliveryId"], d2["deliveryId"], d3["deliveryId"]]
    assert [item["state"] for item in all_del] == ["SENT", "UNKNOWN", "QUEUED"]
    assert all_del[1]["error"]["code"] == "SMTP_RESULT_UNKNOWN"


# ---------------------------------------------------------------------------
# Task 2.2: Artifact/delivery failure isolation & API-REQ-003 delta scenario
# ---------------------------------------------------------------------------


def test_artifact_and_delivery_failures_preserve_solved_run_and_restart_history_isolation(tmp_path):
    """API-REQ-003 delta scenario + API-REQ-004/005/012 failure isolation across restart."""
    path = tmp_path / "failure_isolation.sqlite3"
    repo = Repository(path)
    scope = repo.workspace()

    cfg_1 = repo.save(
        scope, Configuration.model_validate(_make_backfill_month_config(staff1_leave_dates=["2026-11-02"])), None, "f-c1"
    )
    cfg_2_raw = _make_backfill_month_config(staff1_leave_dates=["2026-11-09"])
    for idx, person in enumerate(cfg_2_raw["staff"], start=1):
        person["employeeNumber"] = idx
    cfg_2 = repo.save(scope, Configuration.model_validate(cfg_2_raw), cfg_1["configurationId"], "f-c2")

    pub_1 = _publish_run(repo, scope, cfg_1, key="f-r1", seed=17)
    pub_2 = _publish_run(repo, scope, cfg_2, key="f-r2", seed=42)

    pdf_1 = b"%PDF-1.4\n%REPORT-V1-ORIGINAL\n%%EOF\n"
    pdf_2 = b"%PDF-1.4\n%REPORT-V2-RETRIED\n%%EOF\n"

    # Version 1 report: HTML & PDF READY; one SENT delivery and one FAILED delivery
    rep_1 = repo.create_report(scope, result_id=pub_1["resultId"], data={"version": 1})
    repo.update_report_artifact(scope, rep_1["reportId"], artifact="html", state="READY", content="<html>v1</html>")
    repo.update_report_artifact(scope, rep_1["reportId"], artifact="pdf", state="READY", content=pdf_1)

    del_1_ok = repo.create_delivery(scope, report_id=rep_1["reportId"], recipient="boss@clinic.test", key="v1-d1")
    repo.transition_delivery_state(scope, del_1_ok["deliveryId"], expected_states=("QUEUED",), new_state="SENDING")
    repo.transition_delivery_state(scope, del_1_ok["deliveryId"], expected_states=("SENDING",), new_state="SENT")

    del_1_fail = repo.create_delivery(scope, report_id=rep_1["reportId"], recipient="bad@clinic.test", key="v1-d2")
    repo.transition_delivery_state(scope, del_1_fail["deliveryId"], expected_states=("QUEUED",), new_state="SENDING")
    repo.transition_delivery_state(
        scope,
        del_1_fail["deliveryId"],
        expected_states=("SENDING",),
        new_state="FAILED",
        error={"code": "SMTP_550", "message": "Mailbox unavailable"},
    )

    # Version 2 report: HTML READY, PDF fails first, then write-transaction fails, then retry succeeds
    rep_2 = repo.create_report(scope, result_id=pub_2["resultId"], data={"version": 2})
    repo.update_report_artifact(scope, rep_2["reportId"], artifact="html", state="READY", content="<html>v2</html>")
    rep_2_failed = repo.update_report_artifact(
        scope,
        rep_2["reportId"],
        artifact="pdf",
        state="FAILED",
        error={"code": "CHROMIUM_CRASH", "message": "PDF render failed"},
    )
    assert rep_2_failed["pdfState"] == "FAILED"
    assert rep_2_failed["htmlState"] == "READY"
    assert rep_2_failed["dataState"] == "READY"
    assert repo.get_report_pdf(scope, rep_2["reportId"]) is None

    # Inject SQLite failure during PDF retry write: rolls back cleanly without harming Version 1 or Run 2
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TRIGGER abort_pdf_write BEFORE UPDATE ON reports "
            "WHEN NEW.pdf_state='READY' BEGIN SELECT RAISE(ABORT, 'disk-io-fail'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="disk-io-fail"):
        repo.update_report_artifact(scope, rep_2["reportId"], artifact="pdf", state="READY", content=pdf_2)
    with sqlite3.connect(path) as db:
        db.execute("DROP TRIGGER abort_pdf_write")

    # Still cleanly FAILED before successful retry; Run 2 remains COMPLETED/SOLVED
    mid_rep_2 = repo.get_report(scope, rep_2["reportId"])
    assert mid_rep_2["pdfState"] == "FAILED"
    assert repo.get_run(scope, pub_2["runId"])["jobState"] == "COMPLETED"
    assert repo.get_run(scope, pub_2["runId"])["outcome"] == "SOLVED"

    # Retry PDF generation on same reportId succeeds without re-solving
    repo.update_report_artifact(scope, rep_2["reportId"], artifact="pdf", state="BUILDING")
    rep_2_ready = repo.update_report_artifact(scope, rep_2["reportId"], artifact="pdf", state="READY", content=pdf_2)
    assert rep_2_ready["pdfState"] == "READY"
    assert rep_2_ready["error"] is None

    # Restart repository (API-REQ-003 delta scenario)
    restarted = Repository(path)

    # First-version report returns original PDF, Version 1 result/run, and Version 1 deliveries
    r1_after = restarted.get_report(scope, rep_1["reportId"], include_html=True, include_pdf=True)
    assert r1_after["resultId"] == pub_1["resultId"]
    assert r1_after["runId"] == pub_1["runId"]
    assert r1_after["pdfBytes"] == pdf_1
    r1_deliveries = restarted.list_deliveries(scope, rep_1["reportId"])
    assert [(d["recipient"], d["state"]) for d in r1_deliveries] == [
        ("boss@clinic.test", "SENT"),
        ("bad@clinic.test", "FAILED"),
    ]

    # Second-version report returns PDF2, Version 2 result/run, and ZERO deliveries from Version 1
    r2_after = restarted.get_report(scope, rep_2["reportId"], include_html=True, include_pdf=True)
    assert r2_after["resultId"] == pub_2["resultId"]
    assert r2_after["runId"] == pub_2["runId"]
    assert r2_after["pdfBytes"] == pdf_2
    assert restarted.list_deliveries(scope, rep_2["reportId"]) == []

    # Both solved runs remain intact and published
    assert restarted.list_published_runs(scope, "2026-11")["total"] == 2
    assert restarted.get_run(scope, pub_1["runId"])["finalHash"] == pub_1["finalHash"]
    assert restarted.get_run(scope, pub_2["runId"])["finalHash"] == pub_2["finalHash"]


def test_report_store_does_not_import_ortools():
    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    code = (
        "import sys; "
        "import scheduling.repository, scheduling.report_store; "
        "assert 'ortools' not in sys.modules, f'ortools imported: {[m for m in sys.modules if m.startswith(\"ortools\")]}'"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, "PYTHONPATH": src_dir},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_report_artifact_invariants_expected_states_and_partial_error_recovery(tmp_path):
    path = tmp_path / "artifact_invariants.sqlite3"
    repo = Repository(path)
    scope = repo.workspace()

    cfg = repo.save(scope, Configuration.model_validate(_make_backfill_month_config()), None, "ai-c1")
    pub = _publish_run(repo, scope, cfg, key="ai-r1", seed=11)

    # Bi-directional & non-empty artifact validation on create_report
    with pytest.raises(ValueError):
        repo.create_report(scope, result_id=pub["resultId"], data={}, html="<html>stale</html>", html_state="PENDING")
    with pytest.raises(ValueError):
        repo.create_report(scope, result_id=pub["resultId"], data={}, pdf_bytes=b"stale", pdf_state="FAILED")
    with pytest.raises(ValueError):
        repo.create_report(scope, result_id=pub["resultId"], data={}, html="", html_state="READY")
    with pytest.raises(ValueError):
        repo.create_report(scope, result_id=pub["resultId"], data={}, pdf_bytes=b"", pdf_state="READY")
    with pytest.raises(ValueError):
        repo.create_report(scope, result_id=pub["resultId"], data={}, error={"html": {"code": "NO_FAILED_STATE"}})
    with pytest.raises(ValueError):
        repo.create_report(
            scope,
            result_id=pub["resultId"],
            data={},
            html_state="FAILED",
            error={"code": "FLAT_ERROR_REJECTED"},
        )

    # Create with data_state=PENDING: HTML/PDF cannot start BUILDING/READY until data is READY
    rep_pending_data = repo.create_report(
        scope,
        result_id=pub["resultId"],
        data={},
        template_version="report-data-flow",
        data_state="PENDING",
    )
    with pytest.raises(Conflict, match="REPORT_DATA_NOT_READY"):
        repo.update_report_artifact(scope, rep_pending_data["reportId"], artifact="html", state="BUILDING")
    ready_data = repo.update_report_artifact(
        scope,
        rep_pending_data["reportId"],
        artifact="data",
        state="READY",
        content={"month": "2026-11", "finalized": True},
        expected_states=("PENDING",),
    )
    assert ready_data["dataState"] == "READY"
    assert ready_data["data"] == {"month": "2026-11", "finalized": True}

    # Create with initial html FAILED + keyed error, then fail PDF too, then recover one at a time
    rep = repo.create_report(
        scope,
        result_id=pub["resultId"],
        data={"month": "2026-11"},
        template_version="report-1",
        html_state="FAILED",
        error={"html": {"code": "HTML_INIT_FAIL"}},
    )
    assert rep["error"] == {"html": {"code": "HTML_INIT_FAIL"}}

    # Reject non-None content on non-READY, empty content on READY, and error on non-FAILED
    with pytest.raises(ValueError):
        repo.update_report_artifact(scope, rep["reportId"], artifact="pdf", state="FAILED", content=b"partial")
    with pytest.raises(ValueError):
        repo.update_report_artifact(scope, rep["reportId"], artifact="pdf", state="READY", content=b"")
    with pytest.raises(ValueError):
        repo.update_report_artifact(
            scope, rep["reportId"], artifact="pdf", state="READY", content=b"%PDF-ok", error={"code": "NO"}
        )

    # Fail PDF as well -> both errors preserved independently
    both_failed = repo.update_report_artifact(
        scope,
        rep["reportId"],
        artifact="pdf",
        state="FAILED",
        error={"code": "PDF_CRASH"},
        expected_states=("PENDING",),
    )
    assert both_failed["error"] == {"html": {"code": "HTML_INIT_FAIL"}, "pdf": {"code": "PDF_CRASH"}}

    # Conditional expected_states claim prevents concurrent double-claim
    claimed = repo.update_report_artifact(
        scope, rep["reportId"], artifact="html", state="BUILDING", expected_states=("PENDING", "FAILED")
    )
    assert claimed["htmlState"] == "BUILDING"
    # HTML error cleared on BUILDING, PDF error preserved!
    assert claimed["error"] == {"pdf": {"code": "PDF_CRASH"}}
    with pytest.raises(Conflict, match="REPORT_ARTIFACT_STATE_CONFLICT"):
        repo.update_report_artifact(
            scope, rep["reportId"], artifact="html", state="BUILDING", expected_states=("PENDING", "FAILED")
        )

    # Complete HTML & PDF -> default get_report omits payloads, exposes hasHtml/hasPdf/pdfSize
    repo.update_report_artifact(
        scope, rep["reportId"], artifact="html", state="READY", content="<html>ok</html>", expected_states=("BUILDING",)
    )
    repo.update_report_artifact(
        scope, rep["reportId"], artifact="pdf", state="READY", content=b"%PDF-1.4\nOK", expected_states=("FAILED",)
    )
    meta = repo.get_report(scope, rep["reportId"])
    assert meta is not None
    assert "html" not in meta and "pdfBytes" not in meta
    assert meta["hasHtml"] is True
    assert meta["hasPdf"] is True
    assert meta["pdfSize"] == len(b"%PDF-1.4\nOK")
    assert meta["error"] is None


def test_delivery_cross_report_conflict_multi_workspace_keys_recipient_hardening_and_state_machine(tmp_path):
    path = tmp_path / "delivery_edges.sqlite3"
    repo = Repository(path)
    scope_a = repo.workspace()
    scope_b = str(uuid4())
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO workspaces VALUES (?,'LOCAL','2026-11-01T00:00:00Z')", (scope_b,))

    cfg_a = repo.save(scope_a, Configuration.model_validate(_make_backfill_month_config()), None, "da-c")
    pub_a = _publish_run(repo, scope_a, cfg_a, key="da-r", seed=11)
    rep_a1 = repo.create_report(scope_a, result_id=pub_a["resultId"], data={"v": 1}, template_version="report-1")
    rep_a2 = repo.create_report(scope_a, result_id=pub_a["resultId"], data={"v": 1}, template_version="report-2")

    # Workspace B with distinct staff IDs saves same month and creates its own report
    cfg_b_raw = _make_backfill_month_config()
    for i, person in enumerate(cfg_b_raw["staff"]):
        old_id = person["staffId"]
        new_id = f"00000000-0000-4000-9000-{i + 1:012d}"
        person["staffId"] = new_id
        for fix in cfg_b_raw["fixedAssignments"]:
            if fix["staffId"] == old_id:
                fix["staffId"] = new_id
        for req in cfg_b_raw["requests"]:
            if req["staffId"] == old_id:
                req["staffId"] = new_id
    cfg_b = repo.save(scope_b, Configuration.model_validate(cfg_b_raw), None, "db-c")
    pub_b = _publish_run(repo, scope_b, cfg_b, key="db-r", seed=11)
    rep_b = repo.create_report(scope_b, result_id=pub_b["resultId"], data={"ws": "b"})

    # Recipient control-character & length hardening
    for bad_recipient in ("a@b.test\x0b", "a@b.test\u2028", "a@b.test\x7f", "a" * 310 + "@example.com"):
        with pytest.raises(ValueError):
            repo.create_delivery(scope_a, report_id=rep_a1["reportId"], recipient=bad_recipient, key="bad-rec")

    # Same delivery key in Workspace A and Workspace B both succeed independently (D-DATA-03)
    da = repo.create_delivery(scope_a, report_id=rep_a1["reportId"], recipient="mgr@clinic.test", key="shared-del-key")
    db_del = repo.create_delivery(scope_b, report_id=rep_b["reportId"], recipient="mgr@clinic.test", key="shared-del-key")
    assert da["deliveryId"] != db_del["deliveryId"]

    # Same key + same recipient + DIFFERENT report_id raises IDEMPOTENCY_CONFLICT
    with pytest.raises(Conflict, match="IDEMPOTENCY_CONFLICT"):
        repo.create_delivery(scope_a, report_id=rep_a2["reportId"], recipient="mgr@clinic.test", key="shared-del-key")

    # Illegal delivery state transitions rejected
    for bad_next in ("SENT", "UNKNOWN"):
        with pytest.raises(Conflict, match="DELIVERY_STATE_CONFLICT"):
            repo.transition_delivery_state(scope_a, da["deliveryId"], expected_states=("QUEUED",), new_state=bad_next)
    with pytest.raises(ValueError):
        repo.transition_delivery_state(
            scope_a, da["deliveryId"], expected_states=("QUEUED",), new_state="SENDING", error={"code": "NO"}
        )

    # Allowed QUEUED -> FAILED path; terminal FAILED cannot transition out
    failed_early = repo.transition_delivery_state(
        scope_a,
        da["deliveryId"],
        expected_states=("QUEUED",),
        new_state="FAILED",
        error={"code": "MAIL_NOT_CONFIGURED"},
    )
    assert failed_early["state"] == "FAILED"
    with pytest.raises(Conflict, match="DELIVERY_STATE_CONFLICT"):
        repo.transition_delivery_state(scope_a, da["deliveryId"], expected_states=("FAILED",), new_state="SENDING")

    # SENDING cannot jump back to QUEUED or re-enter SENDING
    d_send = repo.create_delivery(scope_a, report_id=rep_a1["reportId"], recipient="mgr@clinic.test", key="send-edge")
    repo.transition_delivery_state(scope_a, d_send["deliveryId"], expected_states=("QUEUED",), new_state="SENDING")
    for bad_next in ("QUEUED", "SENDING"):
        with pytest.raises(Conflict, match="DELIVERY_STATE_CONFLICT"):
            repo.transition_delivery_state(scope_a, d_send["deliveryId"], expected_states=("SENDING",), new_state=bad_next)

    # Unknown / cross-workspace delivery_id returns NotFound even when expected_states includes a terminal state
    with pytest.raises(NotFound, match="DELIVERY_NOT_FOUND"):
        repo.transition_delivery_state(scope_b, da["deliveryId"], expected_states=("FAILED",), new_state="SENDING")


def test_migrate_existing_v4_database_to_v5_drops_duplicate_index_and_orders_by_seq(tmp_path):
    """Real v4 -> v5 upgrade drops duplicate deliveries_history index, backfills seq, and preserves strict order."""
    path = tmp_path / "legacy_v4.sqlite3"
    sched_dir = Path(__file__).resolve().parents[1] / "src" / "scheduling"
    scope = "d82717a7-af7c-456d-92d3-105747a54145"
    same_ts = "2026-12-25T10:00:00+00:00"

    raw_cfg = _make_backfill_month_config()
    for idx, person in enumerate(raw_cfg["staff"], start=1):
        person["employeeNumber"] = idx
    cfg_snapshot = {"configuration": raw_cfg, "effectivePolicy": effective_policy(raw_cfg)}
    cfg_id = str(uuid4())
    run_id = str(uuid4())
    result_id = str(uuid4())
    report_id = str(uuid4())
    d_ids = [str(uuid4()) for _ in range(3)]

    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys=ON")
        for sql_name in ("schema.sql", "schema_v2.sql", "schema_v3.sql", "schema_v4.sql"):
            db.executescript((sched_dir / sql_name).read_text(encoding="utf-8"))
        db.execute("INSERT INTO workspaces VALUES (?,?,?)", (scope, "LOCAL", same_ts))
        for person in raw_cfg["staff"]:
            db.execute("INSERT INTO staff_registry VALUES (?,?,?,?)", (person["staffId"], scope, person["employeeNumber"], same_ts))
        db.execute(
            "INSERT INTO configuration_versions VALUES (?,?,?,?,?,?,?,?)",
            (cfg_id, scope, "2026-11", 1, POLICY_VERSION, encoded(cfg_snapshot), digest(cfg_snapshot), same_ts),
        )
        db.execute("INSERT INTO configuration_heads VALUES (?,?,?)", (scope, "2026-11", cfg_id))
        db.execute(
            "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                run_id, scope, cfg_id, "2026-11", "COMFORT",
                encoded({"configuration": raw_cfg}), "ih", 7, 5000,
                "COMPLETED", "SOLVED", encoded({"phase": "COMPLETED"}),
                same_ts, same_ts, same_ts, None,
            ),
        )
        db.execute(
            "INSERT INTO run_results VALUES (?,?,?,?,?,?,?,?,?,?)",
            (result_id, scope, run_id, encoded({"ok": 1}), encoded({"ok": 2}), encoded({"ok": True}), "nh", "fh", same_ts, same_ts),
        )
        db.execute(
            """INSERT INTO reports (
                id, workspace_id, result_id, template_version,
                data_state, html_state, pdf_state, error_json,
                created_at, data_json, html, pdf_bytes
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                report_id, scope, result_id, "report-1",
                "READY", "READY", "PENDING", None,
                same_ts, encoded({"ok": True}), "<html/>", None,
            ),
        )
        for idx, did in enumerate(d_ids):
            db.execute(
                "INSERT INTO deliveries (id, workspace_id, report_id, recipient, state, error_json, created_at, sent_at) VALUES (?,?,?,?,?,?,?,?)",
                (did, scope, report_id, f"u{idx}@clinic.tw", "QUEUED", None, same_ts, None),
            )
        assert db.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall() == [(1,), (2,), (3,), (4,)]
        idx_before = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        assert "deliveries_history" in idx_before

    # Open with Repository -> applies schema_v5.sql
    repo = Repository(path)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall() == [
            (v,) for v, _ in MIGRATIONS
        ]
        idx_after = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        assert "deliveries_history" not in idx_after
        assert "deliveries_history_seq" in idx_after
        seqs = [
            row[0]
            for row in db.execute(
                "SELECT seq FROM deliveries WHERE workspace_id=? AND report_id=? ORDER BY seq",
                (scope, report_id),
            )
        ]
        assert seqs == [1, 2, 3]

    # Insert a new delivery and confirm strict seq ordering even with identical created_at
    d4 = repo.create_delivery(scope, report_id=report_id, recipient="u3@clinic.tw", key="d4-key")
    with sqlite3.connect(path) as db:
        db.execute("UPDATE deliveries SET created_at=? WHERE id=?", (same_ts, d4["deliveryId"]))
    listed = repo.list_deliveries(scope, report_id)
    assert [item["deliveryId"] for item in listed] == [*d_ids, d4["deliveryId"]]


