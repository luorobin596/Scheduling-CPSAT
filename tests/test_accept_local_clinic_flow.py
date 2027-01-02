"""End-to-end local acceptance tests for Phase 5.2 accept-local-clinic-flow (T24, clinic-acceptance-profile).

Distinguishes clearly between:
1. Artificial regression month (Task 1.1): fast local flow + comprehensive fault-recovery drills
   (worker interruption, report PDF failure + retry without new run, SMTP mid-DATA disconnect -> UNKNOWN,
   server restart recovery with zero auto-resend & historical readback intact).
2. Actual clinic 2026-12 dual-scenario acceptance (Tasks 1.2 & 1.3): approved parameters from
   docs/clinic-profile.md run end-to-end through real FastAPI + SQLite + spawn CP-SAT solver +
   Chrome PDF + controlled loopback SMTP for BOTH:
   - Scenario 1: 2026-12 without special clinic closure (closedDates=[])
   - Scenario 2: 2026-12 with 2026-12-25 (Friday) special clinic closure (closedDates=["2026-12-25"])
"""

from __future__ import annotations

from copy import deepcopy
from email import policy as email_policy
from email.parser import BytesParser
from pathlib import Path
import time
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient
from tests.conftest import authenticated_client

from scheduling.api import create_app
from scheduling.contracts import Configuration
from scheduling.mail import SmtpMailSender, SmtpSettings
from scheduling.repository import Repository
from scheduling.scoring import extract_month_metrics
from scheduling.snapshots import (
    deserialize_final_snapshot,
    deserialize_normal_snapshot,
    reconstruct_month_input,
    verify_final_snapshot,
)
from tests.conftest import uid
from tests.test_browse_version_schedules import _make_schedule_month_config
from tests.test_deliver_selected_report import (
    LocalSmtpDouble,
    _wait_delivery_terminal,
    _wait_report_ready,
)
from tests.test_execute_saved_month import (
    _poll_until_terminal,
    _save_via_api,
    worker_checkpoint_then_crash,
)


# ---------------------------------------------------------------------------
# Actual clinic 2026-12 configuration builder (mirrors docs/clinic-profile.md)
# ---------------------------------------------------------------------------

SHIFT_A = uid(9001)  # 早 08:00-12:00 (240 min)
SHIFT_B = uid(9002)  # 午 13:30-17:30 (240 min)
SHIFT_C = uid(9003)  # 晚 17:30-21:30 (240 min)

ROLE_ORTHO = uid(9101)  # 骨科
ROLE_PEDS = uid(9102)  # 小兒

STAFF_FT001 = uid(9201)
STAFF_FT002 = uid(9202)
STAFF_FT003 = uid(9203)
STAFF_FT004 = uid(9204)
STAFF_FT005 = uid(9205)


def build_clinic_december_2026_config(
    *,
    closed_dates: list[str] | None = None,
    employee_numbers: list[int | None] | None = None,
) -> dict[str, Any]:
    """Build exact approved docs/clinic-profile.md configuration for 2026-12."""
    weekly_open = [
        {"weekday": wd, "shiftIds": [SHIFT_A, SHIFT_B, SHIFT_C]} for wd in (1, 2, 3, 4, 5)
    ] + [{"weekday": 6, "shiftIds": [SHIFT_A, SHIFT_B]}]

    peds_weekly_open = [
        {"weekday": 1, "shiftIds": [SHIFT_C]},
        {"weekday": 3, "shiftIds": [SHIFT_C]},
        {"weekday": 4, "shiftIds": [SHIFT_B, SHIFT_C]},
    ]

    slots: list[dict[str, Any]] = []
    for wd in (1, 2, 3, 4, 5):
        for sid in (SHIFT_A, SHIFT_B, SHIFT_C):
            slots.append(
                {
                    "weekday": wd,
                    "shiftId": sid,
                    "targetCount": 3,
                    "minimumFullTime": 1,
                    "maximumCount": 3,
                    "roleId": ROLE_ORTHO,
                }
            )
    slots.append(
        {
            "weekday": 6,
            "shiftId": SHIFT_A,
            "targetCount": 3,
            "minimumFullTime": 1,
            "maximumCount": 3,
            "roleId": ROLE_ORTHO,
        }
    )
    slots.append(
        {
            "weekday": 6,
            "shiftId": SHIFT_B,
            "targetCount": 2,
            "minimumFullTime": 1,
            "maximumCount": 2,
            "roleId": ROLE_ORTHO,
        }
    )
    for wd, sid in ((1, SHIFT_C), (3, SHIFT_C), (4, SHIFT_B), (4, SHIFT_C)):
        slots.append(
            {
                "weekday": wd,
                "shiftId": sid,
                "targetCount": 1,
                "minimumFullTime": 1,
                "maximumCount": 1,
                "roleId": ROLE_PEDS,
            }
        )

    daily_distinct_minimums = [
        {"weekday": wd, "roleId": ROLE_ORTHO, "minimumCount": 2} for wd in (1, 2, 3, 4, 5)
    ]

    emp_nums = employee_numbers if employee_numbers is not None else [None, None, None, None, None]
    staff_specs = [
        (STAFF_FT001, "FT001", [ROLE_ORTHO]),
        (STAFF_FT002, "FT002", [ROLE_ORTHO, ROLE_PEDS]),
        (STAFF_FT003, "FT003", [ROLE_ORTHO, ROLE_PEDS]),
        (STAFF_FT004, "FT004", [ROLE_ORTHO]),
        (STAFF_FT005, "FT005", [ROLE_ORTHO]),
    ]
    staff = [
        {
            "staffId": sid,
            "employeeNumber": emp_nums[idx],
            "name": name,
            "employmentType": "FT",
            "roleIds": roles,
            "availableWeekly": deepcopy(weekly_open),
        }
        for idx, (sid, name, roles) in enumerate(staff_specs)
    ]

    fixed_assignments = [
        {
            "templateId": uid(9301),
            "weekday": 1,
            "shiftId": SHIFT_C,
            "roleId": ROLE_PEDS,
            "staffId": STAFF_FT003,
            "allowSubstitution": True,
        },
        {
            "templateId": uid(9302),
            "weekday": 3,
            "shiftId": SHIFT_C,
            "roleId": ROLE_PEDS,
            "staffId": STAFF_FT002,
            "allowSubstitution": True,
        },
        {
            "templateId": uid(9303),
            "weekday": 4,
            "shiftId": SHIFT_B,
            "roleId": ROLE_PEDS,
            "staffId": STAFF_FT002,
            "allowSubstitution": True,
        },
        {
            "templateId": uid(9304),
            "weekday": 4,
            "shiftId": SHIFT_C,
            "roleId": ROLE_PEDS,
            "staffId": STAFF_FT003,
            "allowSubstitution": True,
        },
    ]

    requests = [
        {
            "staffId": STAFF_FT001,
            "submissionState": "SUBMITTED",
            "days": [
                {"date": "2026-12-04", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
                {"date": "2026-12-05", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-12-07", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_A]},
                {"date": "2026-12-11", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
                {"date": "2026-12-12", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-12-16", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
                {"date": "2026-12-19", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_B]},
                {"date": "2026-12-21", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-12-22", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_A]},
                {"date": "2026-12-23", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
                {"date": "2026-12-28", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
                {"date": "2026-12-31", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
            ],
        },
        {
            "staffId": STAFF_FT002,
            "submissionState": "SUBMITTED",
            "days": [
                {"date": "2026-12-24", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
                {"date": "2026-12-26", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-12-31", "kind": "FULL_OFF", "offShiftIds": []},
            ],
        },
        {
            "staffId": STAFF_FT003,
            "submissionState": "SUBMITTED",
            "days": [
                {"date": "2026-12-02", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
                {"date": "2026-12-04", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
                {"date": "2026-12-08", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_A]},
                {"date": "2026-12-09", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-12-15", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_B]},
                {"date": "2026-12-16", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
                {"date": "2026-12-18", "kind": "PARTIAL_OFF", "offShiftIds": [SHIFT_C]},
                {"date": "2026-12-19", "kind": "FULL_OFF", "offShiftIds": []},
            ],
        },
        {
            "staffId": STAFF_FT004,
            "submissionState": "SUBMITTED",
            "days": [
                {"date": "2026-12-05", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-12-09", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-12-14", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-12-26", "kind": "FULL_OFF", "offShiftIds": []},
            ],
        },
        {
            "staffId": STAFF_FT005,
            "submissionState": "SUBMITTED",
            "days": [
                {"date": "2026-12-12", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-12-14", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-12-28", "kind": "FULL_OFF", "offShiftIds": []},
            ],
        },
    ]

    return {
        "schemaVersion": 1,
        "calendar": {"timezone": "Asia/Taipei", "closedWeekdays": [0], "weeklyOpen": weekly_open},
        "shifts": [
            {"shiftId": SHIFT_A, "name": "早", "startTime": "08:00", "endTime": "12:00", "paidMinutes": 240},
            {"shiftId": SHIFT_B, "name": "午", "startTime": "13:30", "endTime": "17:30", "paidMinutes": 240},
            {"shiftId": SHIFT_C, "name": "晚", "startTime": "17:30", "endTime": "21:30", "paidMinutes": 240},
        ],
        "roles": [
            {"roleId": ROLE_ORTHO, "name": "骨科", "weeklyOpen": deepcopy(weekly_open)},
            {"roleId": ROLE_PEDS, "name": "小兒", "weeklyOpen": peds_weekly_open},
        ],
        "coverage": {
            "countingMode": "INDEPENDENT",
            "slots": slots,
            "dailyDistinctMinimums": daily_distinct_minimums,
        },
        "staff": staff,
        "fixedAssignments": fixed_assignments,
        "period": {"month": "2026-12", "closedDates": list(closed_dates or [])},
        "requests": requests,
        "mode": "COMFORT",
        "roleBindings": {"extraRoleIds": [ROLE_ORTHO], "specialPairRoleId": ROLE_ORTHO},
        "comfortPolicy": {
            "applicableWeekdays": [1, 2, 3, 4, 5],
            "acTarget": 1,
            "otherLateTarget": 2,
            "earlyTarget": 2,
            "patternMapping": {
                "late": [[SHIFT_A, SHIFT_C], [SHIFT_B, SHIFT_C], [SHIFT_C]],
                "early": [[SHIFT_A, SHIFT_B], [SHIFT_A], [SHIFT_B]],
                "combination": [SHIFT_A, SHIFT_C],
                "other": [[SHIFT_B, SHIFT_C], [SHIFT_A, SHIFT_B]],
            },
        },
        "presentation": {
            # Default shift text is black; ONLY 小兒 is explicitly colored red (#cc0000).
            "roleTextColors": {ROLE_PEDS: "#cc0000"},
            "sourceColors": {
                "personal": "#cfe2f3",
                "systemRest": "#d9ead3",
                "extra": "#d9ead3",
                "roleClosure": "#f4cccc",
                "clinicClosure": "#d9d9d9",
            },
        },
    }


def _extract_email_parts(raw_bytes: bytes) -> tuple[str, list[tuple[str, bytes]]]:
    msg = BytesParser(policy=email_policy.default).parsebytes(raw_bytes)
    html_part = ""
    attachments: list[tuple[str, bytes]] = []
    for part in msg.walk():
        disp = part.get_content_disposition()
        ctype = part.get_content_type()
        if disp == "attachment":
            attachments.append((part.get_filename() or "", part.get_payload(decode=True) or b""))
        elif ctype == "text/html":
            html_part = part.get_content()
    return html_part, attachments


def _verify_independent_run(run_view: dict[str, Any], *, enforce_weekly_caps: bool = False) -> None:
    """Independently re-run pure-Python hard constraint validator on persisted run snapshot."""
    input_snap = run_view["inputSnapshot"]
    solution = run_view["solution"]
    assert solution is not None
    assert solution["validation"]["normal"]["verified"] is True
    assert solution["validation"]["final"]["verified"] is True
    assert solution["validation"]["normal"]["errors"] == []
    assert solution["validation"]["final"]["errors"] == []

    # Validate raw configuration schema and independently verify both normal + final snapshots.
    config = Configuration.model_validate(input_snap["configuration"])
    month_input = reconstruct_month_input(input_snap, solution["normal"])
    normal_snap = deserialize_normal_snapshot(solution["normal"])
    final_snap = deserialize_final_snapshot(solution["final"])
    errors = verify_final_snapshot(month_input, normal_snap, final_snap)
    assert errors == (), f"Independent verify_final_snapshot found errors: {errors}"

    if enforce_weekly_caps:
        cp = config.comfort_policy
        cap_late = cp.ac_target + cp.other_late_target
        cap_ac = cp.ac_target
        cap_early = cp.early_target
        final_metrics, _ = extract_month_metrics(
            month_input,
            final_snap.assignments,
            normal_snap.virtual_assignments,
            weekly_targets=normal_snap.weekly_targets,
        )
        for wi in range(len(normal_snap.weekly_targets.weeks)):
            for pi in range(len(normal_snap.weekly_targets.staff_ids)):
                assert final_metrics.late[wi][pi] <= cap_late
                assert final_metrics.ac[wi][pi] <= cap_ac
                assert final_metrics.early[wi][pi] <= cap_early


# ---------------------------------------------------------------------------
# Task 1.1: Artificial regression month — full local flow + fault drills
# ---------------------------------------------------------------------------


def test_task_1_1_artificial_month_full_flow_and_fault_recovery_drills(tmp_path: Path, monkeypatch):
    """Task 1.1: Save -> solve -> verify -> browse -> HTML/PDF -> SMTP + interrupt/report-fail/delivery-unknown/restart."""
    db_path = tmp_path / "task_1_1_drills.sqlite3"

    with LocalSmtpDouble() as smtp:
        sender = SmtpMailSender(
            SmtpSettings(
                host=smtp.host,
                port=smtp.port,
                from_address="clinic@example.test",
                security="NONE",
            )
        )

        # ---- Phase A: Complete local happy path (artificial month 2026-11) ----
        app1 = create_app(db_path, start_executor=True, mail_sender=sender, email_delivery_enabled=True)
        with authenticated_client(app1) as client:
            cfg = _make_schedule_month_config(
                month="2026-11",
                staff1_name="人工驗收甲",
                mon_a_target=2,
                staff1_leave_days=[{"date": "2026-11-02", "kind": "FULL_OFF", "offShiftIds": []}],
            )
            saved = _save_via_api(client, cfg, key="t11-cfg-1")
            r_run = client.post(
                "/api/runs",
                headers={"Idempotency-Key": "t11-run-1"},
                json={"configurationId": saved["configurationId"], "seed": 11, "budgetMs": 30000},
            )
            assert r_run.status_code == 202, r_run.text
            run1_id = r_run.json()["data"]["runId"]

            run1_view = _poll_until_terminal(client, run1_id, timeout=30.0)
            assert run1_view["jobState"] == "COMPLETED"
            assert run1_view["outcome"] == "SOLVED"
            assert run1_view["hasFinalSolution"] is True
            _verify_independent_run(run1_view)

            # Auto-generated report -> print-ready HTML & 410 on /pdf
            rep1 = _wait_report_ready(client, run1_id, timeout=30.0)
            html_resp = client.get(f"/api/reports/{rep1['reportId']}")
            assert html_resp.status_code == 200
            html1_text = html_resp.text
            assert "人工驗收甲" in html1_text
            assert run1_view["resultId"] in html1_text
            assert "@page" in html1_text and "size: A4 landscape" in html1_text
            assert ".no-print" in html1_text

            pdf_resp = client.get(f"/api/reports/{rep1['reportId']}/pdf")
            assert pdf_resp.status_code == 410
            assert pdf_resp.json()["error"]["code"] == "SERVER_PDF_REMOVED"

            # Controlled SMTP delivery (tabular HTML body, zero PDF attachments)
            deliv_resp = client.post(
                f"/api/reports/{rep1['reportId']}/deliveries",
                headers={"Idempotency-Key": "t11-deliv-1"},
                json={"recipient": "manager@clinic.test"},
            )
            assert deliv_resp.status_code == 202, deliv_resp.text
            deliv1_id = deliv_resp.json()["data"]["deliveryId"]
            deliv1 = _wait_delivery_terminal(client, deliv1_id)
            assert deliv1["state"] == "SENT"
            assert len(smtp.received) == 1
            body_html, attachments = _extract_email_parts(smtp.received[0]["raw_bytes"])
            assert "人工驗收甲" in body_html
            assert run1_view["resultId"] in body_html
            assert attachments == []

            # Drill 1: SMTP mid-DATA disconnect -> UNKNOWN (zero auto-resend)
            smtp.mode = "drop_after_data"
            r_unk = client.post(
                f"/api/reports/{rep1['reportId']}/deliveries",
                headers={"Idempotency-Key": "t11-deliv-drop"},
                json={"recipient": "manager@clinic.test"},
            )
            assert r_unk.status_code == 202
            deliv_drop = _wait_delivery_terminal(client, r_unk.json()["data"]["deliveryId"])
            assert deliv_drop["state"] == "UNKNOWN"
            smtp.mode = "accept"

        # ---- Phase B: Worker abnormal exit drill (RUNNING -> FAILED with normal checkpoint preserved & unpublished) ----
        app2 = create_app(db_path, worker_target=worker_checkpoint_then_crash, start_executor=True, mail_sender=sender, email_delivery_enabled=True)
        with authenticated_client(app2) as client:
            r_crash = client.post(
                "/api/runs",
                headers={"Idempotency-Key": "t11-run-crash"},
                json={"configurationId": saved["configurationId"], "seed": 12, "budgetMs": 15000},
            )
            assert r_crash.status_code == 202
            crash_run_id = r_crash.json()["data"]["runId"]
            crash_view = _poll_until_terminal(client, crash_run_id, timeout=25.0)
            assert crash_view["jobState"] == "FAILED"
            assert crash_view["hasNormalCheckpoint"] is True
            assert crash_view["hasFinalSolution"] is False
            assert crash_view["solution"] is None

        # ---- Phase C: Report HTML failure + retry without creating a new run ----
        import scheduling.report_service as report_service_mod

        def failing_html_renderer(_data: dict[str, Any]) -> str:
            raise RuntimeError("Simulated HTML template render failure")

        with monkeypatch.context() as mp:
            mp.setattr(report_service_mod, "render_report_html", failing_html_renderer)
            app3 = create_app(db_path, start_executor=True, mail_sender=sender, email_delivery_enabled=True)
            with authenticated_client(app3) as client:
                r_run2 = client.post(
                    "/api/runs",
                    headers={"Idempotency-Key": "t11-run-report-fail"},
                    json={"configurationId": saved["configurationId"], "seed": 13, "budgetMs": 30000},
                )
                assert r_run2.status_code == 202
                run2_id = r_run2.json()["data"]["runId"]
                run2_view = _poll_until_terminal(client, run2_id, timeout=30.0)
                assert run2_view["jobState"] == "COMPLETED"
                assert run2_view["outcome"] == "SOLVED"

                deadline = time.monotonic() + 10.0
                rep2_summary = None
                while time.monotonic() < deadline:
                    rv = client.get(f"/api/runs/{run2_id}").json()["data"]
                    if rv["report"] and rv["report"]["htmlState"] == "FAILED":
                        rep2_summary = rv["report"]
                        break
                    time.sleep(0.05)
                assert rep2_summary is not None
                assert rep2_summary["htmlState"] == "FAILED"
                rep2_id = rep2_summary["reportId"]

        # Simulate hard crash: inject stale RUNNING run, SENDING delivery, and QUEUED delivery via Repository
        repo = Repository(db_path)
        scope = repo.workspace()
        stale_run = repo.create_run(
            scope, configuration_id=saved["configurationId"], key="t11-stale-running", seed=14, budget_ms=15000
        )
        repo.claim_run(scope, stale_run["runId"])
        stale_sending = repo.create_delivery(
            scope,
            report_id=rep1["reportId"],
            recipient="manager@clinic.test",
            key=f"stale-sending-{uuid4()}",
        )
        stale_sending_id = stale_sending["deliveryId"]
        repo.transition_delivery_state(
            scope,
            stale_sending_id,
            expected_states=("QUEUED",),
            new_state="SENDING",
        )
        stale_queued = repo.create_delivery(
            scope,
            report_id=rep1["reportId"],
            recipient="manager@clinic.test",
            key=f"stale-queued-{uuid4()}",
        )
        stale_queued_id = stale_queued["deliveryId"]

        received_before_restart = len(smtp.received)

        # ---- Phase D: Process restart recovery + HTML retry without new run + historical readback ----
        app4 = create_app(db_path, start_executor=True, mail_sender=sender, email_delivery_enabled=True)
        with authenticated_client(app4) as client:
            # 1. Zero auto-resends on restart!
            time.sleep(0.25)
            assert len(smtp.received) == received_before_restart

            # 2. Stale SENDING -> UNKNOWN, stale QUEUED -> FAILED, stale RUNNING -> INTERRUPTED
            assert client.get(f"/api/deliveries/{stale_sending_id}").json()["data"]["state"] == "UNKNOWN"
            assert client.get(f"/api/deliveries/{stale_queued_id}").json()["data"]["state"] == "FAILED"
            assert client.get(f"/api/runs/{stale_run['runId']}").json()["data"]["jobState"] == "INTERRUPTED"

            # 3. Retry failed HTML on rep2 WITHOUT creating any new run
            runs_before_retry = client.get("/api/runs?month=2026-11&pageSize=50").json()["data"]["total"]
            r_retry = client.post(f"/api/reports/{rep2_id}/retry", json={"artifacts": ["html"]})
            assert r_retry.status_code == 200, r_retry.text
            assert r_retry.json()["data"]["htmlState"] == "READY"
            assert client.get(f"/api/reports/{rep2_id}").status_code == 200
            runs_after_retry = client.get("/api/runs?month=2026-11&pageSize=50").json()["data"]["total"]
            assert runs_after_retry == runs_before_retry

            # 4. Historical published Version 1 remains 100% readable after restart
            run1_after = client.get(f"/api/runs/{run1_id}").json()["data"]
            assert run1_after["resultId"] == run1_view["resultId"]
            assert run1_after["solution"]["validation"]["final"]["verified"] is True
            assert client.get(f"/api/reports/{rep1['reportId']}").text == html1_text
            hist_delivs = client.get(f"/api/reports/{rep1['reportId']}/deliveries").json()["data"]["items"]
            states_by_id = {d["deliveryId"]: d["state"] for d in hist_delivs}
            assert states_by_id[deliv1_id] == "SENT"
            assert states_by_id[deliv_drop["deliveryId"]] == "UNKNOWN"
            assert states_by_id[stale_sending_id] == "UNKNOWN"
            assert states_by_id[stale_queued_id] == "FAILED"


# ---------------------------------------------------------------------------
# Tasks 1.2 & 1.3: Actual clinic 2026-12 dual scenarios + cross-layer traceability
# ---------------------------------------------------------------------------


def test_task_1_2_and_1_3_clinic_2026_12_dual_scenarios_end_to_end_traceability(tmp_path: Path):
    """Tasks 1.2 & 1.3: Real 2026-12 clinic profile (no special closure + 12/25 special closure) end-to-end."""
    db_path = tmp_path / "clinic_2026_12_acceptance.sqlite3"

    with LocalSmtpDouble() as smtp:
        sender = SmtpMailSender(
            SmtpSettings(
                host=smtp.host,
                port=smtp.port,
                from_address="clinic-scheduler@example.test",
                security="NONE",
            )
        )

        app = create_app(db_path, start_executor=True, mail_sender=sender, email_delivery_enabled=True)
        with authenticated_client(app) as client:
            # ==== Scenario 1: 2026-12 無特殊全院休診 (closedDates=[]) ====
            cfg_s1 = build_clinic_december_2026_config(closed_dates=[])
            saved_s1 = _save_via_api(client, cfg_s1, key="clinic-2026-12-s1-cfg")
            emp_nums = [p["employeeNumber"] for p in saved_s1["configuration"]["staff"]]
            assert emp_nums == [1, 2, 3, 4, 5]

            r_run_s1 = client.post(
                "/api/runs",
                headers={"Idempotency-Key": "clinic-2026-12-s1-run"},
                json={"configurationId": saved_s1["configurationId"], "seed": 20261201, "budgetMs": 60000},
            )
            assert r_run_s1.status_code == 202, r_run_s1.text
            run_s1_id = r_run_s1.json()["data"]["runId"]
            view_s1 = _poll_until_terminal(client, run_s1_id, timeout=90.0)

            assert view_s1["jobState"] == "COMPLETED"
            assert view_s1["outcome"] == "SOLVED"
            assert view_s1["hasFinalSolution"] is True
            # The previous L15 was early_deficit_squares, now L13 in v3.
            objectives = view_s1["solution"]["normal"]["objectives"]
            assert len(objectives) == 17 and objectives[12]["name"] == "early_deficit_squares"
            assert view_s1["provenPrefixLength"] >= objectives[12]["layer"]
            _verify_independent_run(view_s1, enforce_weekly_caps=True)

            final_s1 = view_s1["solution"]["final"]
            normal_s1 = view_s1["solution"]["normal"]
            assert normal_s1["roleClosures"] == []
            obj_s1 = {o["name"]: int(o["numerator"]) for o in normal_s1["objectives"] if o["denominator"] == "1"}
            assert obj_s1["monthly_singles_spread"] == 0
            assert obj_s1["late_deficit_sum"] == 0
            assert obj_s1["ac_deviation_sum"] == 0
            assert obj_s1["ac_excess_sum"] == 0
            assert obj_s1["ac_deviation_squares"] == 0
            assert obj_s1["early_deficit_sum"] == 0

            # Verify 2026-12-31 (Thu, FT002 FULL_OFF) -> FT003 substitutes Thu B 小兒 + works fixed Thu C 小兒
            dec31_peds = [
                a
                for a in final_s1["tracedAssignments"]
                if a["date"] == "2026-12-31" and a["roleId"] == ROLE_PEDS
            ]
            dec31_by_shift = {a["shiftId"]: a for a in dec31_peds}
            assert dec31_by_shift[SHIFT_B]["staffId"] == STAFF_FT003
            assert dec31_by_shift[SHIFT_B]["source"] == "SUBSTITUTE"
            assert dec31_by_shift[SHIFT_C]["staffId"] == STAFF_FT003
            assert dec31_by_shift[SHIFT_C]["source"] == "FIXED"

            # Verify 2026-12-19 (Sat, FT001 B off) -> FT001 works voluntary single A only
            ft001_dec19 = [
                a for a in final_s1["assignments"] if a["date"] == "2026-12-19" and a["staffId"] == STAFF_FT001
            ]
            assert [a["shiftId"] for a in ft001_dec19] == [SHIFT_A]

            # Verify print-ready HTML report, presentation colors, 410 /pdf & controlled SMTP delivery
            rep_s1 = _wait_report_ready(client, run_s1_id, timeout=30.0)
            html_s1 = client.get(f"/api/reports/{rep_s1['reportId']}")
            assert html_s1.status_code == 200
            html_s1_text = html_s1.text
            for label in ("2026-12", "FT001", "FT002", "FT003", "FT004", "FT005", "小兒", "骨科"):
                assert label in html_s1_text
            assert view_s1["resultId"] in html_s1_text
            assert "@page" in html_s1_text and "size: A4 landscape" in html_s1_text
            assert "print-color-adjust: exact" in html_s1_text
            assert ".no-print" in html_s1_text
            assert "#cc0000" in html_s1_text
            assert "#cfe2f3" in html_s1_text
            assert "#d9ead3" in html_s1_text

            assert client.get(f"/api/reports/{rep_s1['reportId']}/pdf").status_code == 410

            r_deliv_s1 = client.post(
                f"/api/reports/{rep_s1['reportId']}/deliveries",
                headers={"Idempotency-Key": "clinic-2026-12-s1-deliv"},
                json={"recipient": "director@clinic.test"},
            )
            assert r_deliv_s1.status_code == 202
            deliv_s1 = _wait_delivery_terminal(client, r_deliv_s1.json()["data"]["deliveryId"])
            assert deliv_s1["state"] == "SENT"
            assert deliv_s1["resultId"] == view_s1["resultId"]
            assert len(smtp.received) == 1
            email1_html, email1_att = _extract_email_parts(smtp.received[0]["raw_bytes"])
            assert view_s1["resultId"] in email1_html
            assert email1_att == []

            # ==== Scenario 2: 2026-12 全院 2026-12-25 (週五) 特殊休診 ====
            cfg_s2 = build_clinic_december_2026_config(
                closed_dates=["2026-12-25"],
                employee_numbers=emp_nums,
            )
            saved_s2 = _save_via_api(
                client,
                cfg_s2,
                key="clinic-2026-12-s2-cfg",
                base_id=saved_s1["configurationId"],
            )
            r_run_s2 = client.post(
                "/api/runs",
                headers={"Idempotency-Key": "clinic-2026-12-s2-run"},
                json={"configurationId": saved_s2["configurationId"], "seed": 20261225, "budgetMs": 60000},
            )
            assert r_run_s2.status_code == 202, r_run_s2.text
            run_s2_id = r_run_s2.json()["data"]["runId"]
            view_s2 = _poll_until_terminal(client, run_s2_id, timeout=90.0)

            assert view_s2["jobState"] == "COMPLETED"
            assert view_s2["outcome"] == "SOLVED"
            assert view_s2["hasFinalSolution"] is True
            # The previous L15 was early_deficit_squares, now L13 in v3.
            objectives = view_s2["solution"]["normal"]["objectives"]
            assert len(objectives) == 17 and objectives[12]["name"] == "early_deficit_squares"
            assert view_s2["provenPrefixLength"] >= objectives[12]["layer"]
            _verify_independent_run(view_s2, enforce_weekly_caps=True)

            final_s2 = view_s2["solution"]["final"]
            normal_s2 = view_s2["solution"]["normal"]
            assert normal_s2["roleClosures"] == []
            obj_s2 = {o["name"]: int(o["numerator"]) for o in normal_s2["objectives"] if o["denominator"] == "1"}
            assert obj_s2["monthly_singles_spread"] == 0
            assert obj_s2["late_deficit_sum"] == 0
            assert obj_s2["ac_deviation_sum"] == 0
            assert obj_s2["ac_excess_sum"] == 0
            assert obj_s2["ac_deviation_squares"] == 0
            assert obj_s2["early_deficit_sum"] == 0

            # Verify 2026-12-25 has ZERO assignments and ZERO shortfalls (CPF-REQ-016)
            assert [a for a in normal_s2["actualAssignments"] if a["date"] == "2026-12-25"] == []
            assert [a for a in final_s2["assignments"] if a["date"] == "2026-12-25"] == []
            assert [sf for sf in final_s2["remainingShortfalls"] if sf["date"] == "2026-12-25"] == []

            # Verify 2026-12-25 is marked specialClosed + SPECIAL_CLOSURE_SHORT_WEEK (CPF-REQ-016)
            dec25_days = [d for d in normal_s2["normalization"]["days"] if d["date"] == "2026-12-25"]
            assert len(dec25_days) == 1
            assert dec25_days[0]["specialClosed"] is True
            assert dec25_days[0]["countsForMonthMetrics"] is False
            assert dec25_days[0]["openShifts"] == []
            assert dec25_days[0]["virtualWeeklyReason"] == "SPECIAL_CLOSURE_SHORT_WEEK"

            # Verify 2026-12-31 pediatric substitution still holds in Scenario 2
            dec31_peds_s2 = {
                a["shiftId"]: a
                for a in final_s2["tracedAssignments"]
                if a["date"] == "2026-12-31" and a["roleId"] == ROLE_PEDS
            }
            assert dec31_peds_s2[SHIFT_B]["staffId"] == STAFF_FT003
            assert dec31_peds_s2[SHIFT_B]["source"] == "SUBSTITUTE"

            # Verify print-ready HTML report, 410 /pdf & controlled SMTP delivery for Scenario 2
            rep_s2 = _wait_report_ready(client, run_s2_id, timeout=30.0)
            html_s2 = client.get(f"/api/reports/{rep_s2['reportId']}")
            assert html_s2.status_code == 200
            html_s2_text = html_s2.text
            assert view_s2["resultId"] in html_s2_text
            assert "休診" in html_s2_text
            assert "12/25" in html_s2_text or "2026-12-25" in html_s2_text
            assert "#d9d9d9" in html_s2_text
            assert html_s2_text != html_s1_text
            assert client.get(f"/api/reports/{rep_s2['reportId']}/pdf").status_code == 410

            r_deliv_s2 = client.post(
                f"/api/reports/{rep_s2['reportId']}/deliveries",
                headers={"Idempotency-Key": "clinic-2026-12-s2-deliv"},
                json={"recipient": "director@clinic.test"},
            )
            assert r_deliv_s2.status_code == 202
            deliv_s2 = _wait_delivery_terminal(client, r_deliv_s2.json()["data"]["deliveryId"])
            assert deliv_s2["state"] == "SENT"
            assert deliv_s2["resultId"] == view_s2["resultId"]
            assert len(smtp.received) == 2
            email2_html, email2_att = _extract_email_parts(smtp.received[1]["raw_bytes"])
            assert view_s2["resultId"] in email2_html
            assert email2_att == []

        # ==== Restart verification: BOTH 2026-12 versions remain immutable & traceable ====
        app_restarted = create_app(db_path, start_executor=False, mail_sender=sender, email_delivery_enabled=True)
        with authenticated_client(app_restarted) as client:
            listed = client.get("/api/runs?month=2026-12&publishedOnly=true&pageSize=20").json()["data"]
            assert listed["total"] == 2
            by_run_id = {item["runId"]: item for item in listed["items"]}
            assert run_s1_id in by_run_id and run_s2_id in by_run_id
            assert by_run_id[run_s1_id]["configurationId"] != by_run_id[run_s2_id]["configurationId"]
            assert by_run_id[run_s1_id]["resultId"] != by_run_id[run_s2_id]["resultId"]

            # Historical Version 1 & Version 2 frozen HTML reports remain identical after restart
            assert client.get(f"/api/reports/{rep_s1['reportId']}").text == html_s1_text
            assert client.get(f"/api/reports/{rep_s2['reportId']}").text == html_s2_text
            assert len(smtp.received) == 2
