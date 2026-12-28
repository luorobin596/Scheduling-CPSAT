from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
import sqlite3
from uuid import uuid4

import pytest
from pydantic import ValidationError

from scheduling.calendar import RequestConflict, expand
from scheduling.contracts import (
    ClinicSettingsPayload,
    Configuration,
    MonthlyLeavePayload,
    combine_configuration,
    split_configuration,
)
from scheduling.repository import Conflict, LOCAL_WORKSPACE, NotFound, Repository


def _apply_v1_to_v3(db_path: Path) -> None:
    src_dir = Path(__file__).resolve().parents[1] / "src" / "scheduling"
    with sqlite3.connect(db_path) as db:
        db.execute("PRAGMA foreign_keys=ON")
        for fname in ("schema.sql", "schema_v2.sql", "schema_v3.sql"):
            db.executescript((src_dir / fname).read_text(encoding="utf-8"))
        now = datetime.now(UTC).isoformat()
        db.execute("INSERT INTO workspaces VALUES (?, 'LOCAL', ?)", (LOCAL_WORKSPACE, now))
        cfg_id = str(uuid4())
        run_id = str(uuid4())
        result_id = str(uuid4())
        report_id = str(uuid4())
        delivery_id = str(uuid4())
        db.execute(
            "INSERT INTO configuration_versions VALUES (?,?,?,?,?,?,?,?)",
            (cfg_id, LOCAL_WORKSPACE, "2026-11", 1, "comfort-v1", '{"configuration":{},"effectivePolicy":{}}', "h1", now),
        )
        db.execute("INSERT INTO configuration_heads VALUES (?,?,?)", (LOCAL_WORKSPACE, "2026-11", cfg_id))
        db.execute(
            """INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                run_id, LOCAL_WORKSPACE, cfg_id, "2026-11", "COMFORT",
                '{"month":"2026-11"}', "ih1", 0, 1000,
                "COMPLETED", "SOLVED", '{"phase":"COMPLETED"}', now, now, now, None,
            ),
        )
        db.execute(
            "INSERT INTO run_results VALUES (?,?,?,?,?,?,?,?,?,?)",
            (result_id, LOCAL_WORKSPACE, run_id, "{}", "{}", "{}", "nh1", "fh1", now, now),
        )
        db.execute(
            "INSERT INTO reports VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (report_id, LOCAL_WORKSPACE, result_id, "v1", "READY", "READY", "PENDING", None, now, "{}", "<html/>", None),
        )
        db.execute(
            "INSERT INTO deliveries VALUES (?,?,?,?,?,?,?,?)",
            (delivery_id, LOCAL_WORKSPACE, report_id, "a@example.com", "SENT", None, now, now),
        )


def test_schema_v4_upgrade_from_v3_preserves_data_and_foreign_keys(tmp_path):
    db_path = tmp_path / "legacy_v3.sqlite3"
    _apply_v1_to_v3(db_path)

    repo = Repository(db_path)
    with repo.connect() as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        from scheduling.repository import MIGRATIONS

        versions = {r[0] for r in db.execute("SELECT version FROM schema_migrations")}
        assert versions == {v for v, _ in MIGRATIONS}
        assert db.execute("SELECT count(*) FROM runs").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM reports").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM deliveries").fetchone()[0] == 1

        # ACCOUNT workspace is accepted by v4 CHECK constraint
        acct_ws = str(uuid4())
        now = datetime.now(UTC).isoformat()
        db.execute("INSERT INTO workspaces VALUES (?, 'ACCOUNT', ?)", (acct_ws, now))
        # Nullable configuration_id is accepted on runs
        db.execute(
            """INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)""",
            (
                str(uuid4()), acct_ws, None, "2027-01", "COMFORT",
                '{"month":"2027-01"}', "ih2", 0, 1000,
                "QUEUED", None, '{"phase":"QUEUED"}', now, None, None, None,
            ),
        )
        # Foreign keys remain enforced after rebuild
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO clinic_settings VALUES (?, 1, 'comfort-v1', '{}', 'h', ?)",
                (str(uuid4()), now),
            )


def test_contract_split_and_combine_validation(artificial):
    clinic_raw, leave_raw = split_configuration(artificial)
    clinic = ClinicSettingsPayload.model_validate(clinic_raw)
    leave = MonthlyLeavePayload.model_validate(leave_raw)
    combined = combine_configuration(clinic, leave)
    assert combined.period.month == artificial["period"]["month"]
    expand(combined)

    # Invalid clinic reference fails ClinicSettingsPayload directly
    bad_clinic = deepcopy(clinic_raw)
    bad_clinic["staff"][0]["roleIds"] = [str(uuid4())]
    with pytest.raises(ValidationError):
        ClinicSettingsPayload.model_validate(bad_clinic)

    # Partial off reverse-deriving unavailable shift still fails expand()
    shift_ids = [s["shiftId"] for s in clinic_raw["shifts"]]
    if len(shift_ids) >= 2:
        restricted = deepcopy(clinic_raw)
        # Restrict staff[0] on Monday (weekday=1) to only shift_ids[0]
        for row in restricted["staff"][0]["availableWeekly"]:
            if row["weekday"] == 1:
                row["shiftIds"] = [shift_ids[0]]
        # Remove fixed assignments referencing staff[0] so clinic validates cleanly
        restricted["fixedAssignments"] = [
            f for f in restricted["fixedAssignments"] if f["staffId"] != restricted["staff"][0]["staffId"]
        ]
        # 2026-11-02 is a Monday
        bad_leave = {
            "month": "2026-11",
            "closedDates": [],
            "requests": [
                {
                    "staffId": restricted["staff"][0]["staffId"],
                    "submissionState": "SUBMITTED",
                    "days": [
                        {
                            "date": "2026-11-02",
                            "kind": "PARTIAL_OFF",
                            "offShiftIds": [shift_ids[0]],
                        }
                    ],
                }
            ],
        }
        merged = combine_configuration(restricted, bad_leave)
        with pytest.raises(RequestConflict):
            expand(merged)


def test_split_storage_single_clinic_settings_and_monthly_leaves_and_multi_runs(tmp_path, artificial):
    db_path = tmp_path / "split.sqlite3"
    repo = Repository(db_path)
    acct_ws = str(uuid4())
    with repo.connect() as db:
        db.execute("INSERT INTO workspaces VALUES (?, 'ACCOUNT', ?)", (acct_ws, datetime.now(UTC).isoformat()))

    assert repo.get_clinic_settings(acct_ws) is None
    blank_jan = repo.get_monthly_leave(acct_ws, "2027-01")
    assert blank_jan["exists"] is False
    assert blank_jan["closedDates"] == []
    assert blank_jan["requests"] == []

    clinic_raw, _ = split_configuration(artificial)
    # 1. Save clinic settings first time
    saved1 = repo.upsert_clinic_settings(acct_ws, ClinicSettingsPayload.model_validate(clinic_raw))
    assert saved1["exists"] is True
    first_emp_no = saved1["clinicSettings"]["staff"][0]["employeeNumber"]
    assert first_emp_no == 1

    # 2. Save clinic settings second time -> overwrites single row, preserves employeeNumber
    clinic_v2 = deepcopy(saved1["clinicSettings"])
    clinic_v2["staff"][0]["name"] = "改名正職甲"
    saved2 = repo.upsert_clinic_settings(acct_ws, ClinicSettingsPayload.model_validate(clinic_v2))
    assert saved2["clinicSettings"]["staff"][0]["name"] == "改名正職甲"
    assert saved2["clinicSettings"]["staff"][0]["employeeNumber"] == first_emp_no
    with repo.connect() as db:
        assert db.execute("SELECT count(*) FROM clinic_settings WHERE workspace_id=?", (acct_ws,)).fetchone()[0] == 1

    # 3. Save monthly leave for 2027-01 twice -> overwrites single row; 2027-02 separate; 2027-03 blank
    ft_ids = [s["staffId"] for s in saved2["clinicSettings"]["staff"] if s["employmentType"] == "FT"]
    leave_jan_v1 = {
        "month": "2027-01",
        "closedDates": ["2027-01-01"],
        "requests": [
            {"staffId": sid, "submissionState": "SUBMITTED", "days": []}
            for sid in ft_ids
        ],
    }
    res_jan_1 = repo.upsert_monthly_leave(acct_ws, MonthlyLeavePayload.model_validate(leave_jan_v1))
    assert res_jan_1["closedDates"] == ["2027-01-01"]

    leave_jan_v2 = deepcopy(leave_jan_v1)
    leave_jan_v2["closedDates"] = ["2027-01-01", "2027-01-02"]
    res_jan_2 = repo.upsert_monthly_leave(acct_ws, MonthlyLeavePayload.model_validate(leave_jan_v2))
    assert res_jan_2["closedDates"] == ["2027-01-01", "2027-01-02"]

    leave_feb = {
        "month": "2027-02",
        "closedDates": [],
        "requests": [
            {"staffId": sid, "submissionState": "SUBMITTED", "days": []}
            for sid in ft_ids
        ],
    }
    repo.upsert_monthly_leave(acct_ws, MonthlyLeavePayload.model_validate(leave_feb))
    with repo.connect() as db:
        assert db.execute("SELECT count(*) FROM monthly_leaves WHERE workspace_id=?", (acct_ws,)).fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM monthly_leaves WHERE workspace_id=? AND month='2027-01'", (acct_ws,)).fetchone()[0] == 1
    assert repo.get_monthly_leave(acct_ws, "2027-03")["exists"] is False

    # 4. Launch Run #1 in 2027-01
    run1 = repo.create_run_from_split_storage(acct_ws, month="2027-01", key="split-run-1")
    assert run1["configurationId"] is None
    assert run1["inputSnapshot"]["configuration"]["staff"][0]["name"] == "改名正職甲"
    assert run1["inputSnapshot"]["configuration"]["period"]["closedDates"] == ["2027-01-01", "2027-01-02"]

    # Idempotency replay returns same run (even while active)
    run1_replay = repo.create_run_from_split_storage(acct_ws, month="2027-01", key="split-run-1")
    assert run1_replay["runId"] == run1["runId"]
    repo.transition_run_state(acct_ws, run1["runId"], expected_states=("QUEUED",), new_state="INTERRUPTED")

    # 5. Overwrite clinic settings & 2027-01 leave, then launch Run #2
    clinic_v3 = deepcopy(saved2["clinicSettings"])
    clinic_v3["staff"][0]["name"] = "再次改名甲"
    repo.upsert_clinic_settings(acct_ws, ClinicSettingsPayload.model_validate(clinic_v3))
    leave_jan_v3 = deepcopy(leave_jan_v2)
    leave_jan_v3["closedDates"] = []
    repo.upsert_monthly_leave(acct_ws, MonthlyLeavePayload.model_validate(leave_jan_v3))

    run2 = repo.create_run_from_split_storage(acct_ws, month="2027-01", key="split-run-2")
    assert run2["runId"] != run1["runId"]
    assert run2["inputSnapshot"]["configuration"]["staff"][0]["name"] == "再次改名甲"
    assert run2["inputSnapshot"]["configuration"]["period"]["closedDates"] == []
    repo.transition_run_state(acct_ws, run2["runId"], expected_states=("QUEUED",), new_state="INTERRUPTED")

    # Verify Run #1 frozen snapshot is untouched and configuration_versions stayed at 0
    fetched_run1 = repo.get_run(acct_ws, run1["runId"])
    assert fetched_run1 is not None
    assert fetched_run1["inputSnapshot"]["configuration"]["staff"][0]["name"] == "改名正職甲"
    assert fetched_run1["inputSnapshot"]["configuration"]["period"]["closedDates"] == ["2027-01-01", "2027-01-02"]
    with repo.connect() as db:
        assert db.execute("SELECT count(*) FROM runs WHERE workspace_id=? AND month='2027-01'", (acct_ws,)).fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM configuration_versions WHERE workspace_id=?", (acct_ws,)).fetchone()[0] == 0

    # Missing requests confirmation still enforced on blank month (2027-03)
    with pytest.raises(Conflict) as exc_info:
        repo.create_run_from_split_storage(acct_ws, month="2027-03", key="split-run-mar-unconfirmed")
    assert exc_info.value.code == "MISSING_REQUESTS_CONFIRMATION_REQUIRED"
    assert sorted(exc_info.value.details["missingStaffIds"]) == sorted(ft_ids)

    run_mar = repo.create_run_from_split_storage(
        acct_ws,
        month="2027-03",
        key="split-run-mar-confirmed",
        accept_missing_requests=True,
        confirmed_missing_staff_ids=ft_ids,
    )
    assert run_mar["month"] == "2027-03"
    assert run_mar["inputSnapshot"]["missingRequestsConfirmation"]["acceptMissingRequests"] is True

    # Unknown workspace fails cleanly
    with pytest.raises(NotFound):
        repo.upsert_clinic_settings(str(uuid4()), ClinicSettingsPayload.model_validate(clinic_raw))
