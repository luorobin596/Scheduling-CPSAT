from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
import os
from pathlib import Path
import sqlite3
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import FastAPI, Header, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from .calendar import RequestConflict, expand
from .contracts import Configuration, Month, Payload
from .policy import default_presentation
from .repository import Conflict, NotFound, Repository
from .runner import RunExecutor

ROOT = Path(__file__).resolve().parents[2]


class Save(Payload):
    base_configuration_id: UUID | None
    configuration: Configuration


class CreateRun(Payload):
    configuration_id: UUID
    accept_missing_requests: bool = Field(default=False, strict=True)
    confirmed_missing_staff_ids: list[UUID] = Field(default_factory=list)
    seed: int = Field(default=0, strict=True)
    budget_ms: int = Field(default=60_000, strict=True, gt=0, le=600_000)
    mode: Literal["COMFORT"] | None = None


def draft(month):
    return {
        "schemaVersion": 1,
        "calendar": {"timezone": "Asia/Taipei", "closedWeekdays": [], "weeklyOpen": []},
        "shifts": [],
        "roles": [],
        "coverage": {"countingMode": "INDEPENDENT", "slots": [], "dailyDistinctMinimums": []},
        "staff": [],
        "fixedAssignments": [],
        "requests": [],
        "period": {"month": month, "closedDates": []},
        "mode": "COMFORT",
        "roleBindings": {"extraRoleIds": [], "specialPairRoleId": None},
        "comfortPolicy": {
            "applicableWeekdays": [],
            "acTarget": 0,
            "otherLateTarget": 0,
            "earlyTarget": 0,
            "patternMapping": {"late": [], "early": [], "combination": [], "other": []},
        },
        "presentation": default_presentation(),
    }


def error(status, code, message, details=()):
    return JSONResponse({"error": {"code": code, "message": message, "details": list(details)}}, status_code=status)


def _compute_elapsed_ms(run: dict[str, Any], progress: dict[str, Any]) -> int:
    raw = progress.get("elapsedMs")
    raw_ms = raw if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0 else None
    wall_ms: int | None = None
    started_at = run.get("startedAt")
    if started_at:
        try:
            start_dt = datetime.fromisoformat(started_at)
            end_dt = datetime.fromisoformat(run["finishedAt"]) if run.get("finishedAt") else datetime.now(UTC)
            wall_ms = max(0, int((end_dt - start_dt).total_seconds() * 1000))
        except ValueError:
            wall_ms = None
    if run.get("jobState") in ("RUNNING", "INTERRUPTED"):
        if raw_ms is not None and wall_ms is not None:
            return max(raw_ms, wall_ms)
        return wall_ms if wall_ms is not None else (raw_ms or 0)
    if raw_ms is not None:
        return raw_ms
    return wall_ms if wall_ms is not None else 0


def _format_run_summary(run: dict[str, Any]) -> dict[str, Any]:
    progress = run.get("progress") or {}
    solver_info = progress.get("solverInfo")
    if solver_info is None and run.get("normalSnapshot"):
        solver_info = run["normalSnapshot"].get("solverInfo")
    proven_prefix = progress.get("provenPrefix", 0)
    if not isinstance(proven_prefix, int) or isinstance(proven_prefix, bool):
        proven_prefix = 0
    return {
        "runId": run["runId"],
        "configurationId": run["configurationId"],
        "month": run["month"],
        "mode": run["mode"],
        "seed": run["seed"],
        "budgetMs": run["budgetMs"],
        "jobState": run["jobState"],
        "outcome": run["outcome"],
        "phase": progress.get("phase") or run["jobState"],
        "elapsedMs": _compute_elapsed_ms(run, progress),
        "attemptNumber": int(progress.get("attemptNumber", 0) or 0),
        "objectiveStage": progress.get("objectiveStage"),
        "provenPrefixLength": proven_prefix,
        "stopReason": progress.get("stopReason"),
        "solverInfo": solver_info,
        "hasNormalCheckpoint": bool(run["hasNormalCheckpoint"]),
        "hasFinalSolution": bool(run["hasFinalSolution"]),
        "resultId": run["resultId"],
        "createdAt": run["createdAt"],
        "startedAt": run["startedAt"],
        "finishedAt": run["finishedAt"],
        "statusUrl": f"/api/runs/{run['runId']}",
    }


def _format_run_view(run: dict[str, Any], *, repo: Repository, scope: str) -> dict[str, Any]:
    progress = run.get("progress") or {}
    summary = _format_run_summary(run)
    input_snapshot = run.get("inputSnapshot") or {}
    has_final = bool(run["hasFinalSolution"])
    solution = (
        {
            "normal": run.get("normalSnapshot"),
            "final": run.get("finalSnapshot"),
            "validation": run.get("validation"),
        }
        if has_final
        else None
    )
    report_summary = None
    if has_final and run.get("resultId"):
        reports = repo.list_reports_for_result(scope, run["resultId"])
        if reports:
            latest = reports[0]
            rid = latest["reportId"]
            report_summary = {
                "reportId": rid,
                "templateVersion": latest["templateVersion"],
                "dataState": latest["dataState"],
                "htmlState": latest["htmlState"],
                "pdfState": latest["pdfState"],
                "htmlUrl": f"/api/reports/{rid}",
                "pdfUrl": f"/api/reports/{rid}/pdf",
            }

    return {
        **summary,
        "inputHash": run["inputHash"],
        "normalHash": run["normalHash"],
        "finalHash": run["finalHash"],
        "finalizedAt": run["finalizedAt"],
        "error": run["error"],
        "diagnostics": list(progress.get("diagnostics") or []),
        "missingRequestsConfirmation": input_snapshot.get("missingRequestsConfirmation"),
        "inputSnapshot": input_snapshot,
        "solution": solution,
        "report": report_summary,
    }


def create_app(database=None, *, worker_target=None, start_executor: bool = True):
    storage: Repository | None = None
    executor_ref: RunExecutor | None = None

    def repository() -> Repository:
        nonlocal storage
        if storage is None:
            storage = Repository(
                database or Path(os.environ.get("SCHEDULING_DATA_DIR", ROOT / "data")) / "scheduling.sqlite3"
            )
            app.state.repository = storage
        return storage

    def executor() -> RunExecutor:
        nonlocal executor_ref
        if executor_ref is None:
            executor_ref = RunExecutor(repository(), worker_target=worker_target)
            app.state.executor = executor_ref
        return executor_ref

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        repo = repository()
        runner = executor()
        _app.state.repository = repo
        _app.state.executor = runner
        if start_executor:
            runner.start()
        try:
            yield
        finally:
            if start_executor:
                runner.stop()

    app = FastAPI(title="診所排班", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        details = []
        for item in exc.errors():
            ctx = item.get("ctx") or {}
            if item.get("type") == "domain_rule" and "path" in ctx:
                details.append({k: ctx[k] for k in ("path", "staffId", "date", "shiftId", "ruleId", "message") if k in ctx})
            else:
                details.append({"path": ".".join(map(str, item["loc"])), "message": item["msg"]})
        unavailable = any(item["loc"][-1:] == ("mode",) and item.get("input") == "HOURS_TARGET" for item in exc.errors())
        return error(422, "MODE_NOT_AVAILABLE" if unavailable else "INVALID_CONFIGURATION", "請檢查輸入設定", details)

    @app.exception_handler(RequestConflict)
    async def request_conflict(request, exc):
        return error(422, "REQUEST_AVAILABILITY_CONFLICT", exc.details["message"], [exc.details])

    @app.exception_handler(NotFound)
    async def not_found(request, exc):
        return error(404, exc.code, "找不到指定資源")

    @app.exception_handler(Conflict)
    async def conflict(request, exc):
        details = [exc.details] if isinstance(exc.details, dict) else (list(exc.details) if exc.details else [])
        return error(409, exc.code, "設定版本、識別碼或儲存請求與現有紀錄衝突", details)

    @app.exception_handler(sqlite3.OperationalError)
    async def database_error(request, exc):
        if getattr(exc, "sqlite_errorcode", 0) & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return error(503, "DATABASE_BUSY", "資料庫忙碌，請重試")
        return error(500, "INTERNAL_ERROR", "資料庫操作失敗")

    @app.get("/api/configuration")
    def read(month: Month):
        try:
            date.fromisoformat(month + "-01")
        except ValueError:
            return error(422, "INVALID_MONTH", "月份無效")
        repo = repository()
        result = repo.read(repo.workspace(), month)
        return {"data": result or {"configurationId": None, "configuration": draft(month), "effectivePolicy": None}}

    @app.put("/api/configuration")
    def save(body: Save, idempotency_key: Annotated[str, Header(min_length=1)]):
        if not idempotency_key.strip():
            return error(422, "INVALID_IDEMPOTENCY_KEY", "Idempotency-Key 不可為空白")
        expand(body.configuration)
        repo = repository()
        base = str(body.base_configuration_id) if body.base_configuration_id else None
        return {"data": repo.save(repo.workspace(), body.configuration, base, idempotency_key)}

    @app.post("/api/runs", status_code=202)
    def create_run(body: CreateRun, idempotency_key: Annotated[str, Header(min_length=1)]):
        if not idempotency_key.strip():
            return error(422, "INVALID_IDEMPOTENCY_KEY", "Idempotency-Key 不可為空白")
        repo = repository()
        scope = repo.workspace()
        try:
            run = repo.create_run(
                scope,
                configuration_id=body.configuration_id,
                key=idempotency_key,
                seed=body.seed,
                budget_ms=body.budget_ms,
                accept_missing_requests=body.accept_missing_requests,
                confirmed_missing_staff_ids=body.confirmed_missing_staff_ids,
            )
        except Conflict as exc:
            if exc.code == "MISSING_REQUESTS_CONFIRMATION_REQUIRED":
                raw_details = exc.details or {}
                missing_ids = list(raw_details.get("missingStaffIds") or [])
                cfg_ver = repo.read_configuration_version(scope, body.configuration_id)
                staff_lookup = {
                    str(p["staffId"]): p
                    for p in (cfg_ver["configuration"].get("staff", ()) if cfg_ver else ())
                }
                missing_staff = [
                    {
                        "staffId": sid,
                        "employeeNumber": staff_lookup.get(sid, {}).get("employeeNumber"),
                        "name": staff_lookup.get(sid, {}).get("name", sid),
                    }
                    for sid in missing_ids
                ]
                return error(
                    409,
                    "MISSING_REQUESTS_CONFIRMATION_REQUIRED",
                    "本月尚有正職人員未提交排休意願，請確認是否繼續或返回補填",
                    [
                        {
                            "configurationId": str(body.configuration_id),
                            "month": raw_details.get("month"),
                            "missingStaffIds": missing_ids,
                            "missingStaff": missing_staff,
                        }
                    ],
                )
            raise
        except ValueError as exc:
            if str(exc) == "MODE_NOT_AVAILABLE":
                return error(422, "MODE_NOT_AVAILABLE", "第一版尚未開放時數達標型")
            return error(422, "INVALID_RUN_REQUEST", str(exc))

        if executor_ref is not None:
            executor_ref.notify()
        return JSONResponse(
            {
                "data": {
                    "runId": run["runId"],
                    "configurationId": run["configurationId"],
                    "month": run["month"],
                    "jobState": run["jobState"],
                    "statusUrl": f"/api/runs/{run['runId']}",
                }
            },
            status_code=202,
        )

    @app.get("/api/runs")
    def list_runs(
        month: Month,
        page: Annotated[int, Query(ge=1)] = 1,
        page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
        published_only: Annotated[bool, Query(alias="publishedOnly")] = False,
    ):
        try:
            date.fromisoformat(month + "-01")
        except ValueError:
            return error(422, "INVALID_MONTH", "月份無效")
        repo = repository()
        result = repo.list_runs(
            repo.workspace(),
            month,
            published_only=published_only,
            page=page,
            page_size=page_size,
        )
        return {
            "data": {
                "items": [_format_run_summary(item) for item in result["items"]],
                "page": result["page"],
                "pageSize": result["pageSize"],
                "total": result["total"],
            }
        }

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: UUID):
        repo = repository()
        scope = repo.workspace()
        run = repo.get_run(scope, run_id)
        if run is None:
            raise NotFound("RUN_NOT_FOUND")
        return {"data": _format_run_view(run, repo=repo, scope=scope)}

    @app.get("/settings", include_in_schema=False)
    def settings():
        return FileResponse(ROOT / "web/dist/index.html")

    @app.get("/runs", include_in_schema=False)
    @app.get("/runs/{run_id}", include_in_schema=False)
    def runs_page(run_id: str | None = None):
        return FileResponse(ROOT / "web/dist/index.html")

    @app.get("/schedules", include_in_schema=False)
    @app.get("/schedules/{run_id}", include_in_schema=False)
    def schedules_page(run_id: str | None = None):
        return FileResponse(ROOT / "web/dist/index.html")

    app.mount("/", StaticFiles(directory=ROOT / "web/dist", html=True, check_dir=False), name="web")
    return app


app = create_app()
