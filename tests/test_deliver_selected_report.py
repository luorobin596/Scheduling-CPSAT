"""TDD acceptance tests for 5.1 deliver-selected-report (T22 & T23 delivery, API-REQ-005, UI-REQ-006, D-API-07/09/11)."""

from __future__ import annotations

from datetime import UTC, datetime
from email import policy as email_policy
from email.parser import BytesParser
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
from typing import Literal
from uuid import uuid4

from fastapi.testclient import TestClient
from tests.conftest import authenticated_client
import pytest

from scheduling.api import create_app
from scheduling.repository import Repository
from tests.test_browse_version_schedules import _make_schedule_month_config
from tests.test_render_version_reports import _publish_solved_run


# ---------------------------------------------------------------------------
# Controlled pure-Python loopback SMTP test server (tests real smtplib wire I/O)
# ---------------------------------------------------------------------------


class LocalSmtpDouble:
    """Minimal RFC-5321 loopback SMTP server supporting deterministic accept, pre-DATA reject, and mid-DATA drop."""

    def __init__(self) -> None:
        self.mode: Literal["accept", "reject_rcpt", "reject_auth", "drop_after_data"] = "accept"
        self.received: list[dict] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.host, self.port = self._sock.getsockname()
        self._sock.listen(16)
        self._sock.settimeout(0.1)
        self._thread = threading.Thread(target=self._serve, name="local-smtp-double", daemon=True)

    def start(self) -> LocalSmtpDouble:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=3.0)

    def __enter__(self) -> LocalSmtpDouble:
        return self.start()

    def __exit__(self, *_exc) -> None:
        self.stop()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _addr = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            t = threading.Thread(target=self._handle_client, args=(conn,), daemon=True)
            t.start()

    def _handle_client(self, conn: socket.socket) -> None:
        conn.settimeout(5.0)
        mail_from = ""
        rcpt_to: list[str] = []
        try:
            conn.sendall(b"220 localhost ESMTP LocalSmtpDouble\r\n")
            with conn.makefile("rb") as rfile:
                while not self._stop.is_set():
                    raw_line = rfile.readline()
                    if not raw_line:
                        break
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    upper = line.upper()
                    if upper.startswith("EHLO") or upper.startswith("HELO"):
                        conn.sendall(b"250-localhost\r\n250 AUTH PLAIN LOGIN\r\n")
                    elif upper.startswith("AUTH"):
                        if self.mode == "reject_auth":
                            conn.sendall(b"535 5.7.8 Authentication credentials invalid\r\n")
                        else:
                            conn.sendall(b"235 2.7.0 Authentication successful\r\n")
                    elif upper.startswith("MAIL FROM:"):
                        mail_from = line.split(":", 1)[1].strip().strip("<>")
                        conn.sendall(b"250 2.1.0 OK\r\n")
                    elif upper.startswith("RCPT TO:"):
                        if self.mode == "reject_rcpt":
                            conn.sendall(b"550 5.1.1 User unknown\r\n")
                        else:
                            rcpt_to.append(line.split(":", 1)[1].strip().strip("<>"))
                            conn.sendall(b"250 2.1.5 OK\r\n")
                    elif upper == "DATA":
                        conn.sendall(b"354 End data with <CR><LF>.<CR><LF>\r\n")
                        data_chunks: list[bytes] = []
                        while True:
                            chunk = rfile.readline()
                            if not chunk or chunk in (b".\r\n", b".\n"):
                                break
                            if chunk.startswith(b".."):
                                chunk = chunk[1:]
                            data_chunks.append(chunk)
                        raw_msg = b"".join(data_chunks)
                        with self._lock:
                            self.received.append(
                                {"mail_from": mail_from, "rcpt_to": list(rcpt_to), "raw_bytes": raw_msg}
                            )
                        if self.mode == "drop_after_data":
                            # Simulate SMTP server receiving message then connection dropping before 250 OK!
                            conn.close()
                            return
                        conn.sendall(b"250 2.0.0 OK queued\r\n")
                    elif upper == "RSET":
                        mail_from = ""
                        rcpt_to = []
                        conn.sendall(b"250 OK\r\n")
                    elif upper == "QUIT":
                        conn.sendall(b"221 Bye\r\n")
                        break
                    else:
                        conn.sendall(b"250 OK\r\n")
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass


def _wait_report_ready(client: TestClient, run_id: str, timeout: float = 25.0) -> dict:
    r = client.post(f"/api/runs/{run_id}/report")
    assert r.status_code in (200, 202), r.text
    rep_id = r.json()["data"]["reportId"]
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rv = client.get(f"/api/runs/{run_id}").json()["data"]
        if rv["report"] and rv["report"]["htmlState"] == "READY":
            return rv["report"]
        time.sleep(0.1)
    raise AssertionError(f"Report {rep_id} for run {run_id} did not become READY in time")


def _wait_delivery_terminal(client: TestClient, delivery_id: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = client.get(f"/api/deliveries/{delivery_id}")
        assert r.status_code == 200
        item = r.json()["data"]
        if item["state"] in ("SENT", "FAILED", "UNKNOWN"):
            return item
        time.sleep(0.05)
    raise AssertionError(f"Delivery {delivery_id} did not reach terminal state in time")


# ---------------------------------------------------------------------------
# Task 1.1: Deliver historical Alpha version via controlled SMTP double;
#           verify recipient, HTML table body, PDF attachment == Alpha download,
#           and viewing/downloading creates ZERO delivery intents!
# ---------------------------------------------------------------------------


def test_task_1_1_deliver_historical_alpha_version_sends_html_table_without_pdf_attachment(tmp_path):
    from scheduling.mail import SmtpMailSender, SmtpSettings

    db_path = tmp_path / "deliver_alpha.sqlite3"
    repo = Repository(db_path)
    scope = repo.workspace()

    # Publish Alpha (甲版) and Beta (乙版) for the same month
    alpha_cfg = _make_schedule_month_config(
        month="2026-11",
        staff1_name="林甲舊版寄送",
        mon_a_target=3,
        staff1_leave_days=[{"date": "2026-11-02", "kind": "FULL_OFF", "offShiftIds": []}],
    )
    saved_alpha, run_alpha = _publish_solved_run(repo, scope, alpha_cfg, seed=101)

    beta_cfg = _make_schedule_month_config(
        month="2026-11",
        staff1_name="林乙新版未寄",
        mon_a_target=2,
        staff1_leave_days=[],
    )
    for s_new, s_old in zip(beta_cfg["staff"], saved_alpha["configuration"]["staff"], strict=True):
        s_new["employeeNumber"] = s_old["employeeNumber"]
    _, run_beta = _publish_solved_run(
        repo, scope, beta_cfg, base_id=saved_alpha["configurationId"], seed=102
    )

    with LocalSmtpDouble() as smtp:
        sender = SmtpMailSender(
            SmtpSettings(
                host=smtp.host,
                port=smtp.port,
                from_address="clinic@example.test",
                security="NONE",
            )
        )
        app = create_app(db_path, start_executor=False, mail_sender=sender, email_delivery_enabled=True)
        with authenticated_client(app) as client:
            rep_alpha = _wait_report_ready(client, run_alpha["runId"])
            rep_beta = _wait_report_ready(client, run_beta["runId"])

            # Viewing HTML reports MUST NOT create any delivery intents (API-AC-005); /pdf returns 410
            assert client.get(f"/api/reports/{rep_alpha['reportId']}").status_code == 200
            assert client.get(f"/api/reports/{rep_beta['reportId']}").status_code == 200
            assert client.get(f"/api/reports/{rep_alpha['reportId']}/pdf").status_code == 410

            assert client.get(f"/api/reports/{rep_alpha['reportId']}/deliveries").json()["data"]["items"] == []
            assert client.get(f"/api/reports/{rep_beta['reportId']}/deliveries").json()["data"]["items"] == []
            assert len(smtp.received) == 0

            # Deliver historical ALPHA report explicitly to manager@clinic.test
            key = f"deliver-alpha-{uuid4()}"
            r_post = client.post(
                f"/api/reports/{rep_alpha['reportId']}/deliveries",
                headers={"Idempotency-Key": key},
                json={"recipient": "manager@clinic.test"},
            )
            assert r_post.status_code == 202, r_post.text
            created = r_post.json()["data"]
            assert created["reportId"] == rep_alpha["reportId"]
            assert created["resultId"] == run_alpha["resultId"]
            assert created["runId"] == run_alpha["runId"]
            assert created["recipient"] == "manager@clinic.test"
            assert created["state"] == "QUEUED"
            assert created["statusUrl"] == f"/api/deliveries/{created['deliveryId']}"

            final_deliv = _wait_delivery_terminal(client, created["deliveryId"])
            assert final_deliv["state"] == "SENT"
            assert final_deliv["sentAt"] is not None
            assert final_deliv["error"] is None

            # Verify SMTP double received EXACTLY 1 email matching Alpha's HTML table + plain text and ZERO PDF attachments
            assert len(smtp.received) == 1
            raw_record = smtp.received[0]
            assert raw_record["rcpt_to"] == ["manager@clinic.test"]

            parsed = BytesParser(policy=email_policy.default).parsebytes(raw_record["raw_bytes"])
            assert "2026-11" in parsed["Subject"]
            assert run_alpha["runId"][:8] in parsed["Subject"]

            plain_part = parsed.get_body(preferencelist=("plain",))
            assert plain_part is not None
            assert "林甲舊版寄送" in plain_part.get_content()

            html_part = parsed.get_body(preferencelist=("html",))
            assert html_part is not None
            email_html = html_part.get_content()
            assert "<table" in email_html
            assert "林甲舊版寄送" in email_html
            assert "林乙新版未寄" not in email_html
            assert run_alpha["resultId"] in email_html

            attachments = list(parsed.iter_attachments())
            assert attachments == []

            # Delivery history for Alpha has 1 record; Beta has 0
            alpha_list = client.get(f"/api/reports/{rep_alpha['reportId']}/deliveries").json()["data"]["items"]
            assert len(alpha_list) == 1
            assert alpha_list[0]["deliveryId"] == created["deliveryId"]
            assert alpha_list[0]["state"] == "SENT"
            assert client.get(f"/api/reports/{rep_beta['reportId']}/deliveries").json()["data"]["items"] == []


# ---------------------------------------------------------------------------
# Task 1.2: Idempotency replay creates & sends ONCE; different key sends again;
#           conflicting key returns 409; invalid recipient returns 422;
#           cross-workspace returns 404.
# ---------------------------------------------------------------------------


def test_task_1_2_idempotent_replay_explicit_resend_and_isolation(tmp_path):
    from scheduling.mail import SmtpMailSender, SmtpSettings

    db_path = tmp_path / "deliver_idemp.sqlite3"
    repo = Repository(db_path)
    scope = repo.workspace()
    cfg = _make_schedule_month_config(month="2026-11", staff1_name="冪等測試員")
    _, run = _publish_solved_run(repo, scope, cfg, seed=105)

    with LocalSmtpDouble() as smtp:
        sender = SmtpMailSender(
            SmtpSettings(host=smtp.host, port=smtp.port, from_address="clinic@example.test", security="NONE")
        )
        app = create_app(db_path, start_executor=False, mail_sender=sender, email_delivery_enabled=True)
        with authenticated_client(app) as client:
            rep = _wait_report_ready(client, run["runId"])
            rid = rep["reportId"]

            # Invalid recipients rejected with 422 (header injection / malformed)
            for bad in ("", "not-an-email", "a@b.com\r\nBcc: evil@x.com", "a@b.com, c@d.com"):
                r_bad = client.post(
                    f"/api/reports/{rid}/deliveries",
                    headers={"Idempotency-Key": f"bad-{uuid4()}"},
                    json={"recipient": bad},
                )
                assert r_bad.status_code == 422, f"Expected 422 for {bad!r}, got {r_bad.status_code}"

            # Missing/blank Idempotency-Key -> 422
            assert client.post(
                f"/api/reports/{rid}/deliveries",
                headers={"Idempotency-Key": "   "},
                json={"recipient": "ok@clinic.test"},
            ).status_code == 422

            # First intent + immediate replay with SAME key and SAME recipient -> single delivery, single SMTP send!
            key1 = f"same-intent-{uuid4()}"
            r1 = client.post(
                f"/api/reports/{rid}/deliveries",
                headers={"Idempotency-Key": key1},
                json={"recipient": "nurse@clinic.test"},
            )
            assert r1.status_code == 202
            d1_id = r1.json()["data"]["deliveryId"]
            _wait_delivery_terminal(client, d1_id)

            r1_replay = client.post(
                f"/api/reports/{rid}/deliveries",
                headers={"Idempotency-Key": key1},
                json={"recipient": "nurse@clinic.test"},
            )
            assert r1_replay.status_code == 202
            assert r1_replay.json()["data"]["deliveryId"] == d1_id
            time.sleep(0.15)
            assert len(smtp.received) == 1

            # Same key with DIFFERENT recipient -> 409 IDEMPOTENCY_CONFLICT
            r_conflict = client.post(
                f"/api/reports/{rid}/deliveries",
                headers={"Idempotency-Key": key1},
                json={"recipient": "other@clinic.test"},
            )
            assert r_conflict.status_code == 409
            assert r_conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

            # Explicit second intent (NEW Idempotency-Key) on the same report -> creates second delivery and sends!
            key2 = f"second-intent-{uuid4()}"
            r2 = client.post(
                f"/api/reports/{rid}/deliveries",
                headers={"Idempotency-Key": key2},
                json={"recipient": "nurse@clinic.test"},
            )
            assert r2.status_code == 202
            d2_id = r2.json()["data"]["deliveryId"]
            assert d2_id != d1_id
            assert _wait_delivery_terminal(client, d2_id)["state"] == "SENT"
            assert len(smtp.received) == 2

            # Cross-workspace delivery lookup returns 404
            other_scope = str(uuid4())
            with repo.connect() as db:
                db.execute("INSERT INTO workspaces VALUES (?,?,?)", (other_scope, "LOCAL", datetime.now(UTC).isoformat()))
            other_cfg = _make_schedule_month_config(month="2026-11", staff1_name="他院人員")
            remap = {p["staffId"]: str(uuid4()) for p in other_cfg["staff"]}
            for p in other_cfg["staff"]:
                p["staffId"] = remap[p["staffId"]]
            for f in other_cfg["fixedAssignments"]:
                f["staffId"] = remap[f["staffId"]]
            for req in other_cfg["requests"]:
                req["staffId"] = remap[req["staffId"]]
            _, other_run = _publish_solved_run(repo, other_scope, other_cfg, seed=106)
            other_rep = repo.create_report(
                other_scope,
                result_id=other_run["resultId"],
                data={"ok": True},
                html="<html>other</html>",
                html_state="READY",
                pdf_bytes=b"%PDF-1.4\n%%EOF\n",
                pdf_state="READY",
            )
            other_deliv = repo.create_delivery(
                other_scope,
                report_id=other_rep["reportId"],
                recipient="x@other.test",
                key=f"other-{uuid4()}",
            )
            assert client.get(f"/api/deliveries/{other_deliv['deliveryId']}").status_code == 404
            assert client.get(f"/api/reports/{other_rep['reportId']}/deliveries").status_code == 404
            assert client.post(
                f"/api/reports/{other_rep['reportId']}/deliveries",
                headers={"Idempotency-Key": f"x-{uuid4()}"},
                json={"recipient": "x@other.test"},
            ).status_code == 404


# ---------------------------------------------------------------------------
# Task 1.3: Unconfigured SMTP (409 MAIL_NOT_CONFIGURED), definite pre-DATA
#           rejection (FAILED), mid-DATA disconnect (UNKNOWN), and server
#           restart recovery (SENDING -> UNKNOWN, QUEUED -> FAILED, zero auto-resend!)
#           while original schedule and ready report/PDF remain readable/downloadable.
# ---------------------------------------------------------------------------


def test_task_1_3_smtp_unconfigured_definite_failure_ambiguous_unknown_and_restart_recovery(tmp_path, monkeypatch):
    from scheduling.delivery_service import DeliveryService
    from scheduling.mail import SmtpMailSender, SmtpSettings

    # Clear SMTP env vars for unconfigured test
    for var in ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM", "SMTP_SECURITY"):
        monkeypatch.delenv(var, raising=False)

    db_path = tmp_path / "deliver_faults.sqlite3"
    repo = Repository(db_path)
    scope = repo.workspace()
    cfg = _make_schedule_month_config(month="2026-11", staff1_name="故障復原員")
    _, run = _publish_solved_run(repo, scope, cfg, seed=111)

    # 1. Unconfigured SMTP -> 409 MAIL_NOT_CONFIGURED, schedule & HTML/PDF still work!
    app_unconf = create_app(db_path, start_executor=False, email_delivery_enabled=True)
    with authenticated_client(app_unconf) as client:
        rep = _wait_report_ready(client, run["runId"])
        rid = rep["reportId"]

        r_unconf = client.post(
            f"/api/reports/{rid}/deliveries",
            headers={"Idempotency-Key": f"unconf-{uuid4()}"},
            json={"recipient": "admin@clinic.test"},
        )
        assert r_unconf.status_code == 409
        assert r_unconf.json()["error"]["code"] == "MAIL_NOT_CONFIGURED"
        # No spurious delivery created, and schedule + HTML remain fully usable
        assert client.get(f"/api/reports/{rid}/deliveries").json()["data"]["items"] == []
        assert client.get(f"/api/runs/{run['runId']}").json()["data"]["hasFinalSolution"] is True
        assert client.get(f"/api/reports/{rid}").status_code == 200
        assert client.get(f"/api/reports/{rid}/pdf").status_code == 410

    # 2. Definite pre-DATA SMTP rejection -> FAILED; mid-DATA disconnect -> UNKNOWN
    with LocalSmtpDouble() as smtp:
        secret_pw = "super-secret-smtp-password-xyz"
        sender = SmtpMailSender(
            SmtpSettings(
                host=smtp.host,
                port=smtp.port,
                from_address="clinic@example.test",
                username="clinic-user",
                password=secret_pw,
                security="NONE",
            )
        )
        app = create_app(db_path, start_executor=False, mail_sender=sender, email_delivery_enabled=True)
        with authenticated_client(app) as client:
            # 2a. Definite pre-DATA rejection (550 User unknown) -> FAILED
            smtp.mode = "reject_rcpt"
            r_fail = client.post(
                f"/api/reports/{rid}/deliveries",
                headers={"Idempotency-Key": f"fail-{uuid4()}"},
                json={"recipient": "ghost@clinic.test"},
            )
            assert r_fail.status_code == 202
            d_fail = _wait_delivery_terminal(client, r_fail.json()["data"]["deliveryId"])
            assert d_fail["state"] == "FAILED"
            assert d_fail["error"] is not None
            assert secret_pw not in str(d_fail)

            # 2b. Mid-DATA disconnect (server got DATA then dropped before 250 OK) -> UNKNOWN!
            smtp.mode = "drop_after_data"
            r_unk = client.post(
                f"/api/reports/{rid}/deliveries",
                headers={"Idempotency-Key": f"unk-{uuid4()}"},
                json={"recipient": "boss@clinic.test"},
            )
            assert r_unk.status_code == 202
            d_unk = _wait_delivery_terminal(client, r_unk.json()["data"]["deliveryId"])
            assert d_unk["state"] == "UNKNOWN"
            assert d_unk["error"] is not None
            assert secret_pw not in str(d_unk)

            # Original schedule & ready HTML remain unaffected
            assert client.get(f"/api/runs/{run['runId']}").json()["data"]["hasFinalSolution"] is True
            assert client.get(f"/api/reports/{rid}").status_code == 200

        # 3. Simulated crash mid-SENDING and mid-QUEUED -> startup recovery marks SENDING=UNKNOWN, QUEUED=FAILED
        #    and NEVER auto-resends on restart!
        sent_count_before_restart = len(smtp.received)
        d_sending = repo.create_delivery(
            scope, report_id=rid, recipient="crash-sending@clinic.test", key=f"cs-{uuid4()}"
        )
        repo.transition_delivery_state(
            scope, d_sending["deliveryId"], expected_states=("QUEUED",), new_state="SENDING"
        )
        d_queued = repo.create_delivery(
            scope, report_id=rid, recipient="crash-queued@clinic.test", key=f"cq-{uuid4()}"
        )

        smtp.mode = "accept"
        svc_restarted = DeliveryService(repo, mail_sender=sender)
        recovered = svc_restarted.start()
        try:
            assert d_sending["deliveryId"] in recovered["unknownDeliveryIds"]
            assert d_queued["deliveryId"] in recovered["failedDeliveryIds"]

            after_sending = repo.get_delivery(scope, d_sending["deliveryId"])
            after_queued = repo.get_delivery(scope, d_queued["deliveryId"])
            assert after_sending is not None and after_sending["state"] == "UNKNOWN"
            assert after_queued is not None and after_queued["state"] == "FAILED"
            time.sleep(0.15)
            # Restart MUST NOT auto-send any email!
            assert len(smtp.received) == sent_count_before_restart
        finally:
            svc_restarted.stop()


def test_task_1_3_d_api_01_mail_and_delivery_module_boundaries():
    """D-API-01: mail.py has zero ortools/sqlite3/fastapi/playwright; delivery_service & api have zero ortools/playwright."""
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(root / "src")}

    code_mail = (
        "import sys; import scheduling.mail; "
        "bad = [m for m in sys.modules if m == 'ortools' or m.startswith('ortools.') "
        "or m == 'sqlite3' or m.startswith('sqlite3.') "
        "or m == 'fastapi' or m.startswith('fastapi.') "
        "or m == 'playwright' or m.startswith('playwright.')]; "
        "assert not bad, f'Forbidden imports in mail.py: {bad}'"
    )
    proc1 = subprocess.run([sys.executable, "-c", code_mail], env=env, capture_output=True, text=True)
    assert proc1.returncode == 0, proc1.stderr

    code_service_api = (
        "import sys; import scheduling.delivery_service, scheduling.api; "
        "bad = [m for m in sys.modules if m == 'ortools' or m.startswith('ortools.') "
        "or m == 'playwright' or m.startswith('playwright.')]; "
        "assert not bad, f'Forbidden ortools/playwright imports in delivery_service/api: {bad}'"
    )
    proc2 = subprocess.run([sys.executable, "-c", code_service_api], env=env, capture_output=True, text=True)
    assert proc2.returncode == 0, proc2.stderr


def test_review_hardening_email_xss_css_sanitization_and_password_redaction(tmp_path):
    from copy import deepcopy
    from scheduling.mail import (
        MailDeliveryDefiniteFailure,
        SmtpMailSender,
        SmtpSettings,
        build_report_email,
        render_report_email_html,
    )
    from scheduling.reporting import build_report_data
    from tests.test_render_version_reports import _make_152_8_168_synthetic_run

    # 1. Email HTML XSS & CSS injection neutralization
    syn = _make_152_8_168_synthetic_run()
    data = build_report_data(syn)
    tampered = deepcopy(data)
    tampered["legend"]["sourceTints"]["clinicClosure"] = "red; background-image: url(https://evil.example/x)"
    html = render_report_email_html(tampered)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "evil.example" not in html

    # 2. SmtpSettings repr hides password, rejects padded from_address, and rejects non-ASCII password cleanly
    non_ascii_pw = "秘密密碼-secret-999"
    settings_non_ascii = SmtpSettings(
        host="127.0.0.1",
        port=2525,
        from_address="clinic@example.test",
        username="user1",
        password=non_ascii_pw,
        security="NONE",
    )
    assert non_ascii_pw not in repr(settings_non_ascii)

    with pytest.raises(ValueError):
        SmtpSettings(host="127.0.0.1", port=25, from_address=" clinic@example.test ")

    # 3. Real reject_auth + non-ASCII password UnicodeEncodeError -> pre-DATA FAILED with password redacted!
    with LocalSmtpDouble() as smtp:
        smtp.mode = "reject_auth"
        msg = build_report_email(
            report_data=data,
            from_address="clinic@example.test",
            recipient="boss@clinic.test",
        )
        sender_auth = SmtpMailSender(
            SmtpSettings(
                host=smtp.host,
                port=smtp.port,
                from_address="clinic@example.test",
                username="user1",
                password="ascii-secret-password",
                security="NONE",
            )
        )
        with pytest.raises(MailDeliveryDefiniteFailure) as auth_exc:
            sender_auth.send(msg)
        assert auth_exc.value.code == "SMTP_AUTH_FAILED"
        assert "ascii-secret-password" not in str(auth_exc.value)

        # Non-ASCII password causes UnicodeEncodeError inside smtplib.login() BEFORE DATA -> FAILED, redacted!
        smtp.mode = "accept"
        sender_non_ascii = SmtpMailSender(
            SmtpSettings(
                host=smtp.host,
                port=smtp.port,
                from_address="clinic@example.test",
                username="user1",
                password=non_ascii_pw,
                security="NONE",
            )
        )
        with pytest.raises(MailDeliveryDefiniteFailure) as enc_exc:
            sender_non_ascii.send(msg)
        assert non_ascii_pw not in str(enc_exc.value)


def test_review_hardening_report_not_ready_replay_after_smtp_cleared_and_stop_safety(tmp_path, monkeypatch):
    from scheduling.delivery_service import DeliveryService
    from scheduling.repository import Conflict

    db_path = tmp_path / "hardening_delivery.sqlite3"
    repo = Repository(db_path)
    scope = repo.workspace()
    cfg = _make_schedule_month_config(month="2026-11", staff1_name="邊界檢核員")
    _, run = _publish_solved_run(repo, scope, cfg, seed=121)

    # 1. Report with PENDING HTML -> 409 REPORT_NOT_READY
    pending_rep = repo.create_report(
        scope,
        result_id=run["resultId"],
        data={"month": "2026-11"},
        html=None,
        html_state="PENDING",
        pdf_state="PENDING",
    )

    with LocalSmtpDouble() as smtp:
        monkeypatch.setenv("SMTP_HOST", smtp.host)
        monkeypatch.setenv("SMTP_PORT", str(smtp.port))
        monkeypatch.setenv("SMTP_FROM", "clinic@example.test")
        monkeypatch.setenv("SMTP_SECURITY", "NONE")

        app = create_app(db_path, start_executor=False, email_delivery_enabled=True)
        with authenticated_client(app) as client:
            r_not_ready = client.post(
                f"/api/reports/{pending_rep['reportId']}/deliveries",
                headers={"Idempotency-Key": f"nr-{uuid4()}"},
                json={"recipient": "boss@clinic.test"},
            )
            assert r_not_ready.status_code == 409
            assert r_not_ready.json()["error"]["code"] == "REPORT_NOT_READY"

            # Create a second template version with valid frozen report_data & READY HTML (pdf_state still PENDING!)
            from scheduling.reporting import build_report_data
            full_run = repo.get_run(scope, run["runId"])
            ready_rep = repo.create_report(
                scope,
                result_id=run["resultId"],
                template_version="report-1-replay-test",
                data=build_report_data(full_run),
                html="<html>ok</html>",
                html_state="READY",
                pdf_state="PENDING",
            )
            replay_key = f"replay-after-unconf-{uuid4()}"
            r1 = client.post(
                f"/api/reports/{ready_rep['reportId']}/deliveries",
                headers={"Idempotency-Key": replay_key},
                json={"recipient": "boss@clinic.test"},
            )
            assert r1.status_code == 202
            d1_id = r1.json()["data"]["deliveryId"]
            assert _wait_delivery_terminal(client, d1_id)["state"] == "SENT"

            # Now CLEAR SMTP env vars -> replaying same key MUST still replay 202 (NOT 409 MAIL_NOT_CONFIGURED!),
            # and replaying same key with DIFFERENT recipient MUST return 409 IDEMPOTENCY_CONFLICT!
            monkeypatch.delenv("SMTP_HOST", raising=False)
            r_replay = client.post(
                f"/api/reports/{ready_rep['reportId']}/deliveries",
                headers={"Idempotency-Key": replay_key},
                json={"recipient": "boss@clinic.test"},
            )
            assert r_replay.status_code == 202
            assert r_replay.json()["data"]["deliveryId"] == d1_id

            r_mismatch = client.post(
                f"/api/reports/{ready_rep['reportId']}/deliveries",
                headers={"Idempotency-Key": replay_key},
                json={"recipient": "different@clinic.test"},
            )
            assert r_mismatch.status_code == 409
            assert r_mismatch.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

        # 2. Stopped DeliveryService refuses new creations cleanly without orphaning QUEUED rows
        monkeypatch.setenv("SMTP_HOST", smtp.host)
        monkeypatch.setenv("SMTP_PORT", str(smtp.port))
        monkeypatch.setenv("SMTP_FROM", "clinic@example.test")
        monkeypatch.setenv("SMTP_SECURITY", "NONE")
        svc = DeliveryService(repo)
        svc.start()
        svc.stop()
        with pytest.raises(Conflict, match="DELIVERY_SERVICE_STOPPING"):
            svc.create_and_dispatch(
                scope,
                ready_rep["reportId"],
                recipient="after-stop@clinic.test",
                idempotency_key=f"stopped-{uuid4()}",
            )
        assert all(d["state"] != "QUEUED" for d in repo.list_deliveries(scope, ready_rep["reportId"]))


def test_email_html_renders_signed_weekly_target_deviations_and_legacy_payloads():
    from scheduling.mail import render_report_email_html
    from scheduling.reporting import build_report_data
    from tests.test_render_version_reports import _make_152_8_168_synthetic_run

    run = _make_152_8_168_synthetic_run()
    metrics = run["normalSnapshot"]["metrics"]
    metrics["late"] = [[4, 3], [3, 3]]
    metrics["lateTargets"] = [[3, 3], [3, 3]]
    metrics["ac"] = [[2, 1], [1, 1]]
    metrics["acTargets"] = [[1, 1], [1, 1]]
    metrics["early"] = [[1, 2], [2, 2]]
    metrics["earlyTargets"] = [[2, 2], [2, 2]]

    data_r3 = build_report_data(run)
    email_r3 = render_report_email_html(data_r3)
    assert "軟目標偏差明細" in email_r3
    assert "共 3 筆" in email_r3
    assert ">+1</td>" in email_r3
    assert ">-1</td>" in email_r3

    # Exact-match report-3 shows zero-deviation banner.
    metrics["late"] = [[3, 3], [3, 3]]
    metrics["ac"] = [[1, 1], [1, 1]]
    metrics["early"] = [[2, 2], [2, 2]]
    email_exact = render_report_email_html(build_report_data(run))
    assert "無缺口或超標" in email_exact

    # Legacy report-2 frozen payload (without delta/excess keys) renders cleanly under StrictUndefined.
    metrics["late"] = [[4, 3], [3, 3]]
    metrics["ac"] = [[2, 1], [1, 1]]
    metrics["early"] = [[1, 2], [2, 2]]
    legacy_r2 = build_report_data(run, template_version="report-2")
    email_r2 = render_report_email_html(legacy_r2)
    assert "未達軟目標缺口明細" in email_r2
    assert ">-1</td>" in email_r2
    assert ">+1</td>" not in email_r2


def test_email_delivery_disabled_by_default_returns_403_feature_disabled(tmp_path):
    db_path = tmp_path / "email_disabled.sqlite3"
    app = create_app(db_path, start_executor=False)
    sample_id = uuid4()

    with TestClient(app) as client:
        assert app.state.email_delivery_enabled is False
        assert app.state.delivery_service is None

        me = client.get("/api/auth/me")
        assert me.status_code == 200
        assert me.json()["data"]["features"]["emailDeliveryEnabled"] is False

        # Unauthenticated requests hit FEATURE_DISABLED FIRST (before 401 AUTH_REQUIRED or 422 header validation)
        for resp in (
            client.post(f"/api/reports/{sample_id}/deliveries"),
            client.get(f"/api/reports/{sample_id}/deliveries"),
            client.get(f"/api/deliveries/{sample_id}"),
        ):
            assert resp.status_code == 403
            assert resp.json()["error"]["code"] == "FEATURE_DISABLED"

    with authenticated_client(app) as auth_client:
        me_auth = auth_client.get("/api/auth/me")
        assert me_auth.status_code == 200
        assert me_auth.json()["data"]["features"]["emailDeliveryEnabled"] is False

        for resp in (
            auth_client.post(f"/api/reports/{sample_id}/deliveries", json={"recipient": "a@clinic.test"}),
            auth_client.post(f"/api/reports/{sample_id}/deliveries"),
            auth_client.get(f"/api/reports/{sample_id}/deliveries"),
            auth_client.get(f"/api/deliveries/{sample_id}"),
        ):
            assert resp.status_code == 403
            assert resp.json()["error"]["code"] == "FEATURE_DISABLED"



