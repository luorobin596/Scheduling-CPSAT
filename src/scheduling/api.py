from datetime import date
from pathlib import Path
from typing import Annotated
from uuid import UUID
import sqlite3
import os

from fastapi import FastAPI, Header
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .contracts import Configuration, Month, Payload
from .calendar import RequestConflict, expand
from .policy import default_presentation
from .repository import Conflict, Repository

ROOT = Path(__file__).resolve().parents[2]


class Save(Payload):
    base_configuration_id: UUID | None
    configuration: Configuration


def draft(month):
    return {"schemaVersion": 1, "calendar": {"timezone": "Asia/Taipei", "closedWeekdays": [], "weeklyOpen": []},
            "shifts": [], "roles": [], "coverage": {"countingMode": "INDEPENDENT", "slots": [], "dailyDistinctMinimums": []},
            "staff": [], "fixedAssignments": [], "requests": [], "period": {"month": month, "closedDates": []},
            "mode": "COMFORT", "roleBindings": {"extraRoleIds": [], "specialPairRoleId": None},
            "comfortPolicy": {"applicableWeekdays": [], "acTarget": 0, "otherLateTarget": 0, "earlyTarget": 0,
                              "patternMapping": {"late": [], "early": [], "combination": [], "other": []}},
            "presentation": default_presentation()}


def error(status, code, message, details=()):
    return JSONResponse({"error": {"code": code, "message": message, "details": list(details)}}, status_code=status)


def create_app(database=None):
    app = FastAPI(title="診所排班")
    storage = None

    def repository():
        nonlocal storage
        if storage is None:
            storage = Repository(database or Path(os.environ.get("SCHEDULING_DATA_DIR", ROOT / "data")) / "scheduling.sqlite3")
        return storage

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


    @app.exception_handler(Conflict)
    async def conflict(request, exc):
        return error(409, str(exc), "設定版本、識別碼或儲存請求與現有紀錄衝突")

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
        expand(body.configuration)
        repo = repository()
        base = str(body.base_configuration_id) if body.base_configuration_id else None
        return {"data": repo.save(repo.workspace(), body.configuration, base, idempotency_key)}

    @app.get("/settings", include_in_schema=False)
    def settings():
        return FileResponse(ROOT / "web/dist/index.html")


    app.mount("/", StaticFiles(directory=ROOT / "web/dist", html=True, check_dir=False), name="web")
    return app


app = create_app()
