from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
import hmac
import json
import logging
from pathlib import Path
import sqlite3
import threading
from time import monotonic
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field, ValidationError as PydanticValidationError, model_validator
from starlette.concurrency import run_in_threadpool

from .auth import (
    AuthService,
    GoogleOAuthClient,
    HttpGoogleOAuthClient,
    OAUTH_TXN_COOKIE_NAME,
    OAUTH_TXN_COOKIE_PATH,
    OAuthError,
    SESSION_COOKIE_NAME,
)
from .calendar import RequestConflict, expand
from .config import AppConfig, load_config
from .contracts import ClinicSettingsPayload, Configuration, Month, MonthlyLeavePayload, Payload
from .delivery_service import DeliveryService
from .ephemeral import EphemeralGuestStore
from .ops import (
    RequestBodyTooLarge,
    SecurityAndObservabilityMiddleware,
    TrustedProxyMiddleware,
    body_too_large_response,
    init_sentry_if_configured,
)
from .policy import default_presentation
from .rate_limit import InMemorySlidingWindowRateLimiter, RateLimitDecision, RateLimitRule, RateLimiter, check_limits
from .report_service import ReportService
from .reporting import DEFAULT_REPORT_TEMPLATE_VERSION, REPORT_HTML_HEADER_CSP, ReportTemplateVersion
from .repository import Conflict, NotFound, Repository, create_repository
from .runner import RunExecutor

try:
    import psycopg
    from psycopg_pool import PoolClosed as PsycopgPoolClosed, PoolTimeout as PsycopgPoolTimeout
    from .pg_repository import is_transient_pg_api_error
except ImportError:  # pragma: no cover - psycopg is installed in all standard environments
    psycopg = None  # type: ignore[assignment]
    PsycopgPoolTimeout = None  # type: ignore[assignment,misc]
    PsycopgPoolClosed = None  # type: ignore[assignment,misc]

    def is_transient_pg_api_error(_exc: BaseException) -> bool:  # type: ignore[misc]
        return False

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
GUEST_SESSION_HEADER = "X-Guest-Session-Id"


class Save(Payload):
    base_configuration_id: UUID | None
    configuration: Configuration


class SaveClinicSettings(Payload):
    clinic_settings: ClinicSettingsPayload


class SaveMonthlyLeave(Payload):
    monthly_leave: MonthlyLeavePayload


class CreateRun(Payload):
    configuration_id: UUID | None = None
    month: Month | None = None
    accept_missing_requests: bool = Field(default=False, strict=True)
    confirmed_missing_staff_ids: list[UUID] = Field(default_factory=list)
    seed: int = Field(default=0, strict=True)
    budget_ms: int | None = Field(default=None, strict=True, gt=0)
    mode: Literal["COMFORT"] | None = None

    @model_validator(mode="after")
    def require_target(self):
        if self.configuration_id is None and self.month is None:
            raise ValueError("必須指定 month 或 configurationId")
        if self.configuration_id is not None and self.month is not None:
            raise ValueError("不可同時指定 month 與 configurationId")
        return self


class CreateGuestRun(Payload):
    configuration: Configuration
    accept_missing_requests: bool = Field(default=False, strict=True)
    confirmed_missing_staff_ids: list[UUID] = Field(default_factory=list)
    seed: int = Field(default=0, strict=True)
    budget_ms: int | None = Field(default=None, strict=True, gt=0)
    mode: Literal["COMFORT"] | None = None


class CreateReportRequest(Payload):
    template_version: ReportTemplateVersion = DEFAULT_REPORT_TEMPLATE_VERSION


class RetryReportRequest(Payload):
    artifacts: list[Literal["html"]] = Field(default_factory=lambda: ["html"], min_length=1)


class CreateDeliveryRequest(Payload):
    recipient: str = Field(min_length=1, max_length=320)


def default_clinic_settings():
    return {
        "schemaVersion": 1,
        "calendar": {"timezone": "Asia/Taipei", "closedWeekdays": [], "weeklyOpen": []},
        "shifts": [],
        "roles": [],
        "coverage": {"countingMode": "INDEPENDENT", "slots": [], "dailyDistinctMinimums": None},
        "staff": [],
        "fixedAssignments": [],
        "mode": "COMFORT",
        "roleBindings": {"extraRoleIds": None, "specialPairRoleId": None},
        "comfortPolicy": {
            "applicableWeekdays": [],
            "acTarget": 0,
            "otherLateTarget": 0,
            "earlyTarget": 0,
            "patternMapping": {"late": [], "early": [], "combination": [], "other": []},
        },
        "presentation": default_presentation(),
    }


def draft(month):
    return {
        **default_clinic_settings(),
        "requests": [],
        "period": {"month": month, "closedDates": []},
    }


def error(status, code, message, details=(), *, headers: dict[str, str] | None = None):
    merged_headers = {"Cache-Control": "no-store", **(headers or {})}
    return JSONResponse(
        {"error": {"code": code, "message": message, "details": list(details)}},
        status_code=status,
        headers=merged_headers,
    )


def _is_cookie_secure(request: Request, cookie_secure: bool | None = None) -> bool:
    if cookie_secure is not None:
        return cookie_secure
    return request.url.scheme == "https"


def _parse_guest_session_header(raw: str | None) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        return str(UUID(raw.strip()))
    except ValueError:
        return None


def _format_report_summary(report: dict[str, Any]) -> dict[str, Any]:
    rid = report["reportId"]
    return {
        "reportId": rid,
        "resultId": report["resultId"],
        "runId": report["runId"],
        "configurationId": report["configurationId"],
        "month": report["month"],
        "templateVersion": report["templateVersion"],
        "dataState": report["dataState"],
        "htmlState": report["htmlState"],
        "pdfState": report["pdfState"],
        "hasHtml": bool(report.get("hasHtml", report["htmlState"] == "READY")),
        "hasPdf": bool(report.get("hasPdf", report["pdfState"] == "READY")),
        "pdfSize": report.get("pdfSize"),
        "error": report.get("error"),
        "createdAt": report.get("createdAt"),
        "htmlUrl": f"/api/reports/{rid}",
        "printUrl": f"/api/reports/{rid}?print=1",
    }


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
        "effectiveBudgetMs": run["budgetMs"],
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


def _format_run_view(
    run: dict[str, Any],
    *,
    store: Any,
    scope: str,
    queue_ahead: int | None = None,
    queue_tier: str | None = None,
) -> dict[str, Any]:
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
        default_rep = store.get_report_by_result(
            scope, run["resultId"], template_version=DEFAULT_REPORT_TEMPLATE_VERSION
        )
        if default_rep is not None:
            report_summary = _format_report_summary(default_rep)

    return {
        **summary,
        "queueAhead": queue_ahead,
        "queueTier": queue_tier,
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


def _format_delivery_view(delivery: dict[str, Any]) -> dict[str, Any]:
    return {
        **delivery,
        "statusUrl": f"/api/deliveries/{delivery['deliveryId']}",
    }


def _build_missing_staff_list(staff_list: list[dict[str, Any]], missing_ids: list[str]) -> list[dict[str, Any]]:
    lookup = {str(p["staffId"]): p for p in staff_list}
    return [
        {
            "staffId": sid,
            "employeeNumber": lookup.get(sid, {}).get("employeeNumber"),
            "name": lookup.get(sid, {}).get("name", sid),
        }
        for sid in missing_ids
    ]


def create_app(
    database=None,
    *,
    worker_target=None,
    start_executor: bool = True,
    mail_sender=None,
    oauth_client: GoogleOAuthClient | None = None,
    guest_ttl_seconds: float | None = None,
    email_delivery_enabled: bool | None = None,
    rate_limiter: RateLimiter | None = None,
    config: AppConfig | None = None,
):
    cfg = config or load_config()
    email_enabled = cfg.email_delivery_enabled if email_delivery_enabled is None else bool(email_delivery_enabled)
    limiter: RateLimiter = rate_limiter or InMemorySlidingWindowRateLimiter(max_keys=cfg.ratelimit_max_keys)
    init_sentry_if_configured(cfg.sentry_dsn)

    storage: Any = None
    auth_service_ref: AuthService | None = None
    guest_store_ref: EphemeralGuestStore | None = None
    executor_ref: RunExecutor | None = None
    report_service_ref: ReportService | None = None
    guest_report_service_ref: ReportService | None = None
    delivery_service_ref: DeliveryService | None = None

    def _client_ip(request: Request) -> str:
        ip = getattr(request.state, "client_ip", None)
        if isinstance(ip, str) and ip.strip():
            return ip.strip()
        if request.client and request.client.host:
            return request.client.host
        return "unknown"

    def _rate_limited_response(decision: RateLimitDecision) -> JSONResponse:
        retry_after = max(1, int(decision.retry_after_seconds))
        return error(
            429,
            "RATE_LIMITED",
            f"操作過於頻繁，請於 {retry_after} 秒後再試",
            [{"retryAfterSeconds": retry_after}],
            headers={"Retry-After": str(retry_after)},
        )

    def _enforce_rate_limits(rules: list[RateLimitRule], *, consume: bool = True) -> JSONResponse | None:
        decision = check_limits(limiter, rules, consume=consume)
        if not decision.allowed:
            return _rate_limited_response(decision)
        return None

    def _read_rate_limit(request: Request, user_id: str | None) -> JSONResponse | None:
        if user_id:
            return _enforce_rate_limits(
                [RateLimitRule("read_auth", user_id, cfg.rl_read_auth_per_min, 60.0)]
            )
        return _enforce_rate_limits(
            [RateLimitRule("read_guest", _client_ip(request), cfg.rl_read_guest_per_min, 60.0)]
        )

    def _write_rate_limit(request: Request, user_id: str | None) -> JSONResponse | None:
        if user_id:
            return _enforce_rate_limits(
                [RateLimitRule("write_auth", user_id, cfg.rl_write_per_min, 60.0)]
            )
        return _enforce_rate_limits(
            [RateLimitRule("write_guest", _client_ip(request), cfg.rl_write_per_min, 60.0)]
        )

    def repository() -> Any:
        nonlocal storage
        if storage is None:
            if database is not None:
                storage = create_repository(database, database_url_direct=cfg.database_url_direct)
            elif cfg.database_url:
                storage = create_repository(
                    database_url=cfg.database_url,
                    database_url_direct=cfg.database_url_direct,
                )
            else:
                storage = create_repository(cfg.data_dir / "scheduling.sqlite3")
            app.state.repository = storage
        return storage

    def auth_service() -> AuthService:
        nonlocal auth_service_ref
        if auth_service_ref is None:
            effective_oauth = oauth_client or HttpGoogleOAuthClient(
                client_id=cfg.google_client_id,
                client_secret=cfg.google_client_secret,
                redirect_uri=cfg.google_redirect_uri,
            )
            auth_service_ref = AuthService(
                repository(),
                oauth_client=effective_oauth,
                session_ttl_seconds=cfg.session_ttl_seconds,
                session_secret=cfg.session_secret,
            )
            app.state.auth_service = auth_service_ref
        return auth_service_ref

    def guest_store() -> EphemeralGuestStore:
        nonlocal guest_store_ref
        if guest_store_ref is None:
            guest_store_ref = EphemeralGuestStore(
                ttl_seconds=guest_ttl_seconds,
                queue_heartbeat_seconds=cfg.guest_queue_heartbeat_seconds,
                queue_max_wait_seconds=cfg.guest_queue_max_wait_seconds,
            )
            app.state.guest_store = guest_store_ref
        return guest_store_ref

    def reports() -> ReportService:
        nonlocal report_service_ref
        if report_service_ref is None:
            report_service_ref = ReportService(repository())
            app.state.report_service = report_service_ref
        return report_service_ref

    def guest_reports() -> ReportService:
        nonlocal guest_report_service_ref
        if guest_report_service_ref is None:
            guest_report_service_ref = ReportService(guest_store())
            app.state.guest_report_service = guest_report_service_ref
        return guest_report_service_ref

    def deliveries() -> DeliveryService:
        nonlocal delivery_service_ref
        if delivery_service_ref is None:
            delivery_service_ref = DeliveryService(repository(), mail_sender=mail_sender)
            app.state.delivery_service = delivery_service_ref
        return delivery_service_ref

    def executor() -> RunExecutor:
        nonlocal executor_ref
        if executor_ref is None:
            executor_ref = RunExecutor(
                repository(),
                ephemeral_store=guest_store(),
                worker_target=worker_target,
                on_run_published=lambda scope, run_id: reports().ensure_report_for_run(scope, run_id),
                on_ephemeral_run_published=lambda scope, run_id: guest_reports().ensure_report_for_run(scope, run_id),
            )
            app.state.executor = executor_ref
        return executor_ref

    def _cookie_secure(request: Request) -> bool:
        return _is_cookie_secure(request, cfg.cookie_secure)

    def _clear_oauth_txn_cookie(resp: JSONResponse | RedirectResponse, request: Request) -> None:
        resp.delete_cookie(
            key=OAUTH_TXN_COOKIE_NAME,
            path=OAUTH_TXN_COOKIE_PATH,
            httponly=True,
            samesite="lax",
            secure=_cookie_secure(request),
        )

    def _clear_session_cookie(resp: JSONResponse, request: Request) -> None:
        resp.delete_cookie(
            key=SESSION_COOKIE_NAME,
            path="/",
            httponly=True,
            samesite="lax",
            secure=_cookie_secure(request),
        )

    def resolve_auth_session(request: Request) -> dict[str, Any] | None:
        raw_token = request.cookies.get(SESSION_COOKIE_NAME)
        session = auth_service().resolve_session(raw_token)
        if session is not None:
            request.state.auth_mode = "account"
            request.state.workspace_id = session["workspaceId"]
        return session

    def resolve_run_context(request: Request) -> tuple[bool, Any, ReportService, str, str | None] | None:
        """Return (is_authenticated, store, report_service, scope, user_id) or None if neither session nor guest header."""
        session = resolve_auth_session(request)
        if session is not None:
            return True, repository(), reports(), session["workspaceId"], session["userId"]
        guest_sid = _parse_guest_session_header(request.headers.get(GUEST_SESSION_HEADER))
        if guest_sid is not None:
            request.state.auth_mode = "guest"
            request.state.workspace_id = None
            return False, guest_store(), guest_reports(), guest_sid, None
        return None

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        repo = repository()
        auth_svc = auth_service()
        g_store = guest_store()
        rep_svc = reports()
        g_rep_svc = guest_reports()
        deliv_svc = deliveries() if email_enabled else None
        runner = executor()
        _app.state.config = cfg
        _app.state.email_delivery_enabled = email_enabled
        _app.state.rate_limiter = limiter
        _app.state.repository = repo
        _app.state.auth_service = auth_svc
        _app.state.guest_store = g_store
        _app.state.report_service = rep_svc
        _app.state.guest_report_service = g_rep_svc
        _app.state.delivery_service = deliv_svc
        _app.state.executor = runner
        rep_svc.start()
        g_rep_svc.start()
        if deliv_svc is not None:
            deliv_svc.start()
        else:
            repo.recover_deliveries_on_startup()
        if start_executor:
            runner.start()
        try:
            yield
        finally:
            if start_executor:
                runner.stop()
            if deliv_svc is not None:
                deliv_svc.stop()
            g_rep_svc.stop()
            rep_svc.stop()
            if hasattr(repo, "close"):
                repo.close()

    app = FastAPI(title="診所排班", lifespan=lifespan)
    app.state.config = cfg
    app.state.email_delivery_enabled = email_enabled
    app.state.rate_limiter = limiter
    # Starlette executes middlewares LIFO: Security runs inner, TrustedProxy runs outermost.
    app.add_middleware(SecurityAndObservabilityMiddleware, config=cfg)
    app.add_middleware(
        TrustedProxyMiddleware,
        trusted_proxies=cfg.trusted_proxies,
        trust_cf_header=cfg.trust_cf_header,
    )

    @app.exception_handler(RequestBodyTooLarge)
    async def request_body_too_large(_request, exc: RequestBodyTooLarge):
        return body_too_large_response(exc.max_bytes)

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
        if exc.code == "ACTIVE_RUN_EXISTS":
            return error(409, exc.code, "目前已有排班工作正在排隊或計算中，請等待完成後再送出", details)
        if exc.code == "GUEST_CONCURRENT_RUN_LIMIT":
            return error(409, exc.code, "目前已有訪客排班工作正在排隊或計算中，請等待完成後再試", details)
        return error(409, exc.code, "設定版本、識別碼或儲存請求與現有紀錄衝突", details)

    @app.exception_handler(sqlite3.OperationalError)
    async def database_error(request, exc):
        if getattr(exc, "sqlite_errorcode", 0) & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return error(503, "DATABASE_BUSY", "資料庫忙碌，請重試", headers={"Retry-After": "2"})
        return error(500, "INTERNAL_ERROR", "資料庫操作失敗")

    def _route_label(request: Request) -> str:
        route_obj = request.scope.get("route")
        route_path = getattr(route_obj, "path", None)
        return route_path if isinstance(route_path, str) and route_path else "<unmatched>"

    if psycopg is not None:
        @app.exception_handler(psycopg.Error)
        async def postgres_error_handler(request: Request, exc):
            sqlstate = getattr(exc, "sqlstate", None)
            if is_transient_pg_api_error(exc):
                logger.warning(
                    "PostgreSQL transient error (%s, sqlstate=%s) on %s",
                    type(exc).__name__,
                    sqlstate,
                    _route_label(request),
                )
                return error(503, "DATABASE_BUSY", "資料庫忙碌或連線逾時，請稍後重試", headers={"Retry-After": "2"})
            logger.error(
                "PostgreSQL error (%s, sqlstate=%s) on %s",
                type(exc).__name__,
                sqlstate,
                _route_label(request),
            )
            return error(500, "INTERNAL_ERROR", "資料庫操作失敗")

    for _pool_exc_cls in (PsycopgPoolTimeout, PsycopgPoolClosed):
        if _pool_exc_cls is not None:
            @app.exception_handler(_pool_exc_cls)
            async def postgres_pool_error(request: Request, exc):
                logger.warning(
                    "PostgreSQL pool error (%s) on %s",
                    type(exc).__name__,
                    _route_label(request),
                )
                return error(503, "DATABASE_BUSY", "資料庫忙碌或連線逾時，請稍後重試", headers={"Retry-After": "2"})

    @app.exception_handler(Exception)
    async def unhandled_exception(request, exc):
        logger.exception("Unhandled exception on %s %s", request.method, _route_label(request))
        return error(500, "INTERNAL_ERROR", "伺服器發生非預期錯誤")

    # ------------------------------------------------------------------
    # Health Probes (Non-DB-waking by default)
    # ------------------------------------------------------------------

    deep_probe_lock = threading.Lock()
    deep_probe_cache: dict[str, Any] = {"ts": 0.0, "ok": False}

    def _check_readyz_deep_token(request: Request) -> bool:
        expected = cfg.readyz_deep_token
        if not expected:
            is_https_context = bool(
                (cfg.public_origin and cfg.public_origin.startswith("https://"))
                or request.url.scheme == "https"
            )
            return not is_https_context
        auth_header = request.headers.get("authorization") or ""
        if auth_header.lower().startswith("bearer "):
            provided = auth_header[7:].strip()
        else:
            provided = (request.headers.get("x-readyz-token") or "").strip()
        return bool(provided) and hmac.compare_digest(provided, expected)

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return JSONResponse({"status": "ok"}, headers={"Cache-Control": "no-store"})

    @app.get("/readyz", include_in_schema=False)
    def readyz(request: Request, deep: bool = False):
        executor_ok = (not start_executor) or (executor_ref is not None and executor_ref.is_alive())
        checks: dict[str, str] = {"executor": "ok" if executor_ok else "down"}
        if deep:
            if not _check_readyz_deep_token(request):
                return error(403, "READYZ_FORBIDDEN", "未授權的深度就緒探針請求")
            now_mono = monotonic()
            cached_ok: bool | None = None
            with deep_probe_lock:
                if deep_probe_cache["ts"] > 0.0 and (now_mono - deep_probe_cache["ts"]) < 5.0:
                    cached_ok = bool(deep_probe_cache["ok"])
            if cached_ok is not None:
                db_ok = cached_ok
            else:
                try:
                    db_ok = bool(repository().ping())
                except Exception:
                    db_ok = False
                with deep_probe_lock:
                    deep_probe_cache["ts"] = monotonic()
                    deep_probe_cache["ok"] = db_ok
            checks["database"] = "ok" if db_ok else "error"
        ready = all(value == "ok" for value in checks.values())
        return JSONResponse(
            {"status": "ready" if ready else "not_ready", "checks": checks},
            status_code=200 if ready else 503,
            headers={"Cache-Control": "no-store"},
        )

    # ------------------------------------------------------------------
    # Google OAuth 2.0 Authentication & Session Endpoints
    # ------------------------------------------------------------------

    @app.get("/api/auth/me")
    def auth_me(request: Request):
        auth = auth_service()
        session = resolve_auth_session(request)
        limited = _read_rate_limit(request, session["userId"] if session is not None else None)
        if limited is not None:
            return limited
        features = {
            "emailDeliveryEnabled": email_enabled,
            "guestSchedulingEnabled": cfg.guest_scheduling_enabled,
        }
        if session is None:
            return JSONResponse(
                {
                    "data": {
                        "authenticated": False,
                        "oauthConfigured": auth.is_oauth_configured(),
                        "features": features,
                        "supportEmail": cfg.support_email,
                        "user": None,
                    }
                },
                headers={"Cache-Control": "no-store"},
            )
        return JSONResponse(
            {
                "data": {
                    "authenticated": True,
                    "oauthConfigured": auth.is_oauth_configured(),
                    "features": features,
                    "supportEmail": cfg.support_email,
                    "user": {
                        "userId": session["userId"],
                        "workspaceId": session["workspaceId"],
                        "email": session["email"],
                        "name": session["name"],
                        "pictureUrl": session["pictureUrl"],
                    },
                }
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/auth/google/login")
    def google_oauth_login(request: Request, return_to: Annotated[str | None, Query(alias="returnTo")] = None):
        limited = _enforce_rate_limits([RateLimitRule("oauth", _client_ip(request), cfg.rl_oauth_per_min, 60.0)])
        if limited is not None:
            return limited
        auth = auth_service()
        # In production (SCHEDULING_PUBLIC_ORIGIN configured), never trust dynamic Host / X-Forwarded-Host.
        if cfg.public_origin:
            redirect_uri = f"{cfg.public_origin}/api/auth/google/callback"
        else:
            redirect_uri = str(request.url_for("google_oauth_callback"))
        try:
            auth_url, _state, txn_cookie = auth.begin_login(redirect_uri=redirect_uri, return_to=return_to)
        except OAuthError as exc:
            return error(503 if exc.code == "OAUTH_NOT_CONFIGURED" else 400, exc.code, exc.message)
        resp = RedirectResponse(url=auth_url, status_code=302, headers={"Cache-Control": "no-store"})
        resp.set_cookie(
            key=OAUTH_TXN_COOKIE_NAME,
            value=txn_cookie,
            httponly=True,
            samesite="lax",
            secure=_cookie_secure(request),
            path=OAUTH_TXN_COOKIE_PATH,
            max_age=auth.state_ttl_seconds,
        )
        return resp

    @app.get("/api/auth/google/callback", name="google_oauth_callback")
    def google_oauth_callback(
        request: Request,
        code: str | None = None,
        state: str | None = None,
        oauth_error: Annotated[str | None, Query(alias="error")] = None,
    ):
        limited = _enforce_rate_limits([RateLimitRule("oauth", _client_ip(request), cfg.rl_oauth_per_min, 60.0)])
        if limited is not None:
            return limited
        if oauth_error:
            resp = RedirectResponse(url="/settings?authError=cancelled", status_code=302, headers={"Cache-Control": "no-store"})
            _clear_oauth_txn_cookie(resp, request)
            return resp
        auth = auth_service()
        txn_cookie = request.cookies.get(OAUTH_TXN_COOKIE_NAME)
        old_session_cookie = request.cookies.get(SESSION_COOKIE_NAME)
        try:
            _user, raw_token, return_to = auth.complete_login(
                state=state,
                code=code,
                txn_cookie=txn_cookie,
                revoke_token=old_session_cookie,
            )
        except OAuthError as exc:
            resp = error(400, exc.code, exc.message)
            _clear_oauth_txn_cookie(resp, request)
            return resp
        resp = RedirectResponse(url=return_to, status_code=302, headers={"Cache-Control": "no-store"})
        _clear_oauth_txn_cookie(resp, request)
        resp.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=raw_token,
            httponly=True,
            samesite="lax",
            secure=_cookie_secure(request),
            path="/",
            max_age=auth.session_ttl_seconds,
        )
        return resp

    @app.post("/api/auth/logout")
    def auth_logout(request: Request):
        raw_token = request.cookies.get(SESSION_COOKIE_NAME)
        session = resolve_auth_session(request)
        limited = _write_rate_limit(request, session["userId"] if session is not None else None)
        if limited is not None:
            return limited
        auth_service().revoke_session(raw_token)
        resp = JSONResponse({"data": {"loggedOut": True}}, headers={"Cache-Control": "no-store"})
        _clear_session_cookie(resp, request)
        return resp

    @app.delete("/api/auth/account")
    def delete_account(request: Request):
        session = resolve_auth_session(request)
        if session is None:
            limited = _write_rate_limit(request, None)
            if limited is not None:
                return limited
            return error(401, "AUTH_REQUIRED", "請先使用 Google 帳號登入")
        limited = _write_rate_limit(request, session["userId"])
        if limited is not None:
            return limited
        workspace_id = session["workspaceId"]
        active_run_ids = repository().delete_account_workspace(session["userId"], workspace_id)
        if active_run_ids and executor_ref is not None:
            executor_ref.cancel_runs(set(active_run_ids))
        if delivery_service_ref is not None:
            delivery_service_ref.cancel_workspace_deliveries(workspace_id)
        resp = JSONResponse({"data": {"deleted": True}}, headers={"Cache-Control": "no-store"})
        _clear_session_cookie(resp, request)
        return resp

    # ------------------------------------------------------------------
    # Split Persistent Storage Endpoints (Authenticated Workspaces Only)
    # ------------------------------------------------------------------

    @app.get("/api/clinic-settings")
    def read_clinic_settings(request: Request):
        session = resolve_auth_session(request)
        if session is None:
            limited = _read_rate_limit(request, None)
            if limited is not None:
                return limited
            return error(401, "AUTH_REQUIRED", "請先使用 Google 帳號登入")
        limited = _read_rate_limit(request, session["userId"])
        if limited is not None:
            return limited
        repo = repository()
        saved = repo.get_clinic_settings(session["workspaceId"])
        if saved is None:
            return JSONResponse(
                {
                    "data": {
                        "exists": False,
                        "schemaVersion": 1,
                        "policyVersion": None,
                        "clinicSettings": default_clinic_settings(),
                        "effectivePolicy": None,
                        "contentHash": None,
                        "updatedAt": None,
                    }
                },
                headers={"Cache-Control": "no-store"},
            )
        return JSONResponse({"data": saved}, headers={"Cache-Control": "no-store"})

    @app.put("/api/clinic-settings")
    def save_clinic_settings(request: Request, body: SaveClinicSettings):
        session = resolve_auth_session(request)
        if session is None:
            limited = _write_rate_limit(request, None)
            if limited is not None:
                return limited
            return error(401, "AUTH_REQUIRED", "請先使用 Google 帳號登入")
        limited = _write_rate_limit(request, session["userId"])
        if limited is not None:
            return limited
        repo = repository()
        saved = repo.upsert_clinic_settings(session["workspaceId"], body.clinic_settings)
        return JSONResponse({"data": saved}, headers={"Cache-Control": "no-store"})

    @app.get("/api/monthly-leaves")
    def read_monthly_leave(request: Request, month: Month):
        try:
            date.fromisoformat(month + "-01")
        except ValueError:
            return error(422, "INVALID_MONTH", "月份無效")
        session = resolve_auth_session(request)
        if session is None:
            limited = _read_rate_limit(request, None)
            if limited is not None:
                return limited
            return error(401, "AUTH_REQUIRED", "請先使用 Google 帳號登入")
        limited = _read_rate_limit(request, session["userId"])
        if limited is not None:
            return limited
        repo = repository()
        return JSONResponse(
            {"data": repo.get_monthly_leave(session["workspaceId"], month)},
            headers={"Cache-Control": "no-store"},
        )

    @app.put("/api/monthly-leaves")
    def save_monthly_leave(request: Request, body: SaveMonthlyLeave):
        session = resolve_auth_session(request)
        if session is None:
            limited = _write_rate_limit(request, None)
            if limited is not None:
                return limited
            return error(401, "AUTH_REQUIRED", "請先使用 Google 帳號登入")
        limited = _write_rate_limit(request, session["userId"])
        if limited is not None:
            return limited
        repo = repository()
        try:
            saved = repo.upsert_monthly_leave(session["workspaceId"], body.monthly_leave)
        except Exception as exc:
            from pydantic import ValidationError as PydanticValidationError

            if isinstance(exc, PydanticValidationError):
                details = []
                for item in exc.errors():
                    ctx = item.get("ctx") or {}
                    if item.get("type") == "domain_rule" and "path" in ctx:
                        details.append(
                            {k: ctx[k] for k in ("path", "staffId", "date", "shiftId", "ruleId", "message") if k in ctx}
                        )
                    else:
                        details.append({"path": ".".join(map(str, item["loc"])), "message": item["msg"]})
                return error(422, "INVALID_CONFIGURATION", "請檢查當月排休設定", details)
            raise
        return JSONResponse({"data": saved}, headers={"Cache-Control": "no-store"})

    # ------------------------------------------------------------------
    # Legacy Monolithic Configuration Endpoints (Authenticated Scope)
    # ------------------------------------------------------------------

    @app.get("/api/configuration")
    def read(request: Request, month: Month):
        try:
            date.fromisoformat(month + "-01")
        except ValueError:
            return error(422, "INVALID_MONTH", "月份無效")
        session = resolve_auth_session(request)
        if session is None:
            limited = _read_rate_limit(request, None)
            if limited is not None:
                return limited
            return error(401, "AUTH_REQUIRED", "請先使用 Google 帳號登入")
        limited = _read_rate_limit(request, session["userId"])
        if limited is not None:
            return limited
        repo = repository()
        result = repo.read(session["workspaceId"], month)
        return {"data": result or {"configurationId": None, "configuration": draft(month), "effectivePolicy": None}}

    @app.put("/api/configuration")
    def save(request: Request, body: Save, idempotency_key: Annotated[str, Header(min_length=1)]):
        if not idempotency_key.strip():
            return error(422, "INVALID_IDEMPOTENCY_KEY", "Idempotency-Key 不可為空白")
        session = resolve_auth_session(request)
        if session is None:
            limited = _write_rate_limit(request, None)
            if limited is not None:
                return limited
            return error(401, "AUTH_REQUIRED", "請先使用 Google 帳號登入")
        limited = _write_rate_limit(request, session["userId"])
        if limited is not None:
            return limited
        expand(body.configuration)
        repo = repository()
        base = str(body.base_configuration_id) if body.base_configuration_id else None
        return {"data": repo.save(session["workspaceId"], body.configuration, base, idempotency_key)}

    # ------------------------------------------------------------------
    # Guest Ephemeral Run & Clear Endpoints (Zero SQLite Persistence)
    # ------------------------------------------------------------------

    @app.post("/api/guest/runs", status_code=202)
    def create_guest_run(
        request: Request,
        body: CreateGuestRun,
        idempotency_key: Annotated[str, Header(min_length=1)],
        x_guest_session_id: Annotated[str | None, Header(alias=GUEST_SESSION_HEADER)] = None,
    ):
        if executor_ref is not None and executor_ref.is_draining():
            return error(
                503,
                "SERVICE_DRAINING",
                "系統正在更新重啟中，暫停受理新排班，請稍候重試",
                headers={"Retry-After": "5"},
            )
        if not cfg.guest_scheduling_enabled:
            return error(
                503,
                "GUEST_SCHEDULING_DISABLED",
                "目前暫停未登入訪客排班，請登入診所帳號使用或稍後再試",
                headers={"Retry-After": "60"},
            )
        if not idempotency_key.strip():
            return error(422, "INVALID_IDEMPOTENCY_KEY", "Idempotency-Key 不可為空白")
        guest_sid = _parse_guest_session_header(x_guest_session_id)
        if guest_sid is None:
            return error(422, "INVALID_GUEST_SESSION", "缺少有效的訪客暫存工作階段識別碼")

        default_guest_budget = min(45_000, cfg.max_guest_budget_ms)
        effective_budget_ms = default_guest_budget if body.budget_ms is None else body.budget_ms
        if effective_budget_ms > cfg.max_guest_budget_ms:
            return error(
                422,
                "INVALID_BUDGET",
                f"訪客排班運算上限為 {cfg.max_guest_budget_ms // 1000} 秒（{cfg.max_guest_budget_ms} ms）",
                [{"path": "budgetMs", "maxBudgetMs": cfg.max_guest_budget_ms}],
            )

        client_ip = _client_ip(request)
        core_rules = [
            RateLimitRule("guest_run_10m", client_ip, cfg.rl_guest_run_per_10min, 600.0),
            RateLimitRule("guest_run_1h", client_ip, cfg.rl_guest_run_per_hour, 3600.0),
        ]
        g_store = guest_store()
        pre_decision = check_limits(limiter, core_rules, consume=False)
        if not pre_decision.allowed and not g_store.has_run_idempotency(guest_sid, "guest_run_create", idempotency_key):
            return _rate_limited_response(pre_decision)

        replay_tracker: list[bool] = []
        try:
            run = g_store.create_guest_run(
                guest_sid,
                configuration_model=body.configuration,
                key=idempotency_key,
                seed=body.seed,
                budget_ms=effective_budget_ms,
                accept_missing_requests=body.accept_missing_requests,
                confirmed_missing_staff_ids=body.confirmed_missing_staff_ids,
                client_ip=client_ip,
                max_queued=cfg.max_guest_queue,
                replay_tracker=replay_tracker,
            )
        except Conflict as exc:
            if exc.code == "SERVICE_BUSY":
                return error(
                    503,
                    "SERVICE_BUSY",
                    "目前排班佇列已滿，請稍後再試",
                    headers={"Retry-After": "15"},
                )
            if exc.code == "MISSING_REQUESTS_CONFIRMATION_REQUIRED":
                raw_details = exc.details or {}
                missing_ids = list(raw_details.get("missingStaffIds") or [])
                staff_dump = [p.model_dump(mode="json", by_alias=True) for p in body.configuration.staff]
                return error(
                    409,
                    "MISSING_REQUESTS_CONFIRMATION_REQUIRED",
                    "本月尚有正職人員未提交排休意願，請確認是否繼續或返回補填",
                    [
                        {
                            "configurationId": None,
                            "month": raw_details.get("month"),
                            "missingStaffIds": missing_ids,
                            "missingStaff": _build_missing_staff_list(staff_dump, missing_ids),
                        }
                    ],
                )
            raise
        except ValueError as exc:
            if str(exc) == "MODE_NOT_AVAILABLE":
                return error(422, "MODE_NOT_AVAILABLE", "第一版尚未開放時數達標型")
            return error(422, "INVALID_RUN_REQUEST", str(exc))

        is_replay = bool(replay_tracker and replay_tracker[-1])
        if not is_replay:
            check_limits(limiter, core_rules, consume=True)
        if executor_ref is not None and not is_replay:
            executor_ref.notify()
        return JSONResponse(
            {
                "data": {
                    "runId": run["runId"],
                    "configurationId": run["configurationId"],
                    "month": run["month"],
                    "jobState": run["jobState"],
                    "effectiveBudgetMs": run["budgetMs"],
                    "statusUrl": f"/api/runs/{run['runId']}",
                }
            },
            status_code=202,
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/guest/session/clear")
    async def clear_guest_session(
        request: Request,
        x_guest_session_id: Annotated[str | None, Header(alias=GUEST_SESSION_HEADER)] = None,
    ):
        guest_sid = _parse_guest_session_header(x_guest_session_id)
        if guest_sid is None:
            raw_body = await request.body()
            if raw_body:
                try:
                    parsed = json.loads(raw_body.decode("utf-8"))
                    if isinstance(parsed, dict):
                        guest_sid = _parse_guest_session_header(parsed.get("guestSessionId"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    guest_sid = None
        if guest_sid is not None:
            active_run_ids = guest_store().clear_session(guest_sid)
            if active_run_ids and executor_ref is not None:
                executor_ref.cancel_runs(active_run_ids)
        return JSONResponse({"data": {"cleared": True}}, headers={"Cache-Control": "no-store"})

    # ------------------------------------------------------------------
    # Run & Report Endpoints (Authenticated SQLite / Guest Ephemeral)
    # ------------------------------------------------------------------

    @app.post("/api/runs", status_code=202)
    def create_run(
        request: Request,
        body: CreateRun,
        idempotency_key: Annotated[str, Header(min_length=1)],
    ):
        if executor_ref is not None and executor_ref.is_draining():
            return error(
                503,
                "SERVICE_DRAINING",
                "系統正在更新重啟中，暫停受理新排班，請稍候重試",
                headers={"Retry-After": "5"},
            )
        if not idempotency_key.strip():
            return error(422, "INVALID_IDEMPOTENCY_KEY", "Idempotency-Key 不可為空白")
        session = resolve_auth_session(request)
        if session is None:
            limited = _write_rate_limit(request, None)
            if limited is not None:
                return limited
            return error(401, "AUTH_REQUIRED", "請先使用 Google 帳號登入")

        default_auth_budget = min(60_000, cfg.max_auth_budget_ms)
        effective_budget_ms = default_auth_budget if body.budget_ms is None else body.budget_ms
        if effective_budget_ms > cfg.max_auth_budget_ms:
            return error(
                422,
                "INVALID_BUDGET",
                f"已登入排班運算上限為 {cfg.max_auth_budget_ms // 1000} 秒（{cfg.max_auth_budget_ms} ms）",
                [{"path": "budgetMs", "maxBudgetMs": cfg.max_auth_budget_ms}],
            )

        user_id = session["userId"]
        scope = session["workspaceId"]
        op_name = "run_create" if body.configuration_id is not None else "run_create_split"
        core_rules = [
            RateLimitRule("auth_run_1m", user_id, cfg.rl_auth_run_per_min, 60.0),
            RateLimitRule("auth_run_1h", user_id, cfg.rl_auth_run_per_hour, 3600.0),
        ]
        repo = repository()
        pre_decision = check_limits(limiter, core_rules, consume=False)
        if not pre_decision.allowed and not repo.has_run_idempotency(scope, op_name, idempotency_key):
            return _rate_limited_response(pre_decision)

        replay_tracker: list[bool] = []
        try:
            if body.configuration_id is not None:
                run = repo.create_run(
                    scope,
                    configuration_id=body.configuration_id,
                    key=idempotency_key,
                    seed=body.seed,
                    budget_ms=effective_budget_ms,
                    accept_missing_requests=body.accept_missing_requests,
                    confirmed_missing_staff_ids=body.confirmed_missing_staff_ids,
                    max_queued=cfg.max_auth_queue,
                    replay_tracker=replay_tracker,
                )
            else:
                assert body.month is not None
                run = repo.create_run_from_split_storage(
                    scope,
                    month=body.month,
                    key=idempotency_key,
                    seed=body.seed,
                    budget_ms=effective_budget_ms,
                    accept_missing_requests=body.accept_missing_requests,
                    confirmed_missing_staff_ids=body.confirmed_missing_staff_ids,
                    max_queued=cfg.max_auth_queue,
                    replay_tracker=replay_tracker,
                )
        except Conflict as exc:
            if exc.code == "SERVICE_BUSY":
                return error(
                    503,
                    "SERVICE_BUSY",
                    "目前排班佇列已滿，請稍後再試",
                    headers={"Retry-After": "15"},
                )
            if exc.code == "MISSING_REQUESTS_CONFIRMATION_REQUIRED":
                raw_details = exc.details or {}
                missing_ids = list(raw_details.get("missingStaffIds") or [])
                if body.configuration_id is not None:
                    cfg_ver = repo.read_configuration_version(scope, body.configuration_id)
                    staff_list = list(cfg_ver["configuration"].get("staff", ())) if cfg_ver else []
                    cfg_id_out: str | None = str(body.configuration_id)
                else:
                    clinic_saved = repo.get_clinic_settings(scope)
                    staff_list = list(clinic_saved["clinicSettings"].get("staff", ())) if clinic_saved else []
                    cfg_id_out = None
                return error(
                    409,
                    "MISSING_REQUESTS_CONFIRMATION_REQUIRED",
                    "本月尚有正職人員未提交排休意願，請確認是否繼續或返回補填",
                    [
                        {
                            "configurationId": cfg_id_out,
                            "month": raw_details.get("month"),
                            "missingStaffIds": missing_ids,
                            "missingStaff": _build_missing_staff_list(staff_list, missing_ids),
                        }
                    ],
                )
            raise
        except Exception as exc:
            from pydantic import ValidationError as PydanticValidationError

            if isinstance(exc, PydanticValidationError):
                details = []
                for item in exc.errors():
                    ctx = item.get("ctx") or {}
                    if item.get("type") == "domain_rule" and "path" in ctx:
                        details.append(
                            {k: ctx[k] for k in ("path", "staffId", "date", "shiftId", "ruleId", "message") if k in ctx}
                        )
                    else:
                        details.append({"path": ".".join(map(str, item["loc"])), "message": item["msg"]})
                return error(422, "INVALID_CONFIGURATION", "請檢查輸入設定", details)
            if isinstance(exc, ValueError):
                if str(exc) == "MODE_NOT_AVAILABLE":
                    return error(422, "MODE_NOT_AVAILABLE", "第一版尚未開放時數達標型")
                return error(422, "INVALID_RUN_REQUEST", str(exc))
            raise

        is_replay = bool(replay_tracker and replay_tracker[-1])
        if not is_replay:
            check_limits(limiter, core_rules, consume=True)
        if executor_ref is not None and not is_replay:
            executor_ref.notify()
        return JSONResponse(
            {
                "data": {
                    "runId": run["runId"],
                    "configurationId": run["configurationId"],
                    "month": run["month"],
                    "jobState": run["jobState"],
                    "effectiveBudgetMs": run["budgetMs"],
                    "statusUrl": f"/api/runs/{run['runId']}",
                }
            },
            status_code=202,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/runs")
    def list_runs(
        request: Request,
        month: Month,
        page: Annotated[int, Query(ge=1)] = 1,
        page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
        published_only: Annotated[bool, Query(alias="publishedOnly")] = False,
    ):
        try:
            date.fromisoformat(month + "-01")
        except ValueError:
            return error(422, "INVALID_MONTH", "月份無效")
        ctx = resolve_run_context(request)
        if ctx is None:
            limited = _read_rate_limit(request, None)
            if limited is not None:
                return limited
            return JSONResponse(
                {"data": {"items": [], "page": page, "pageSize": page_size, "total": 0}},
                headers={"Cache-Control": "no-store"},
            )
        _is_auth, store, _rep_svc, scope, user_id = ctx
        limited = _read_rate_limit(request, user_id)
        if limited is not None:
            return limited
        result = store.list_runs(
            scope,
            month,
            published_only=published_only,
            page=page,
            page_size=page_size,
        )
        return JSONResponse(
            {
                "data": {
                    "items": [_format_run_summary(item) for item in result["items"]],
                    "page": result["page"],
                    "pageSize": result["pageSize"],
                    "total": result["total"],
                }
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/runs/{run_id}")
    def get_run(request: Request, run_id: UUID):
        ctx = resolve_run_context(request)
        if ctx is None:
            limited = _read_rate_limit(request, None)
            if limited is not None:
                return limited
            raise NotFound("RUN_NOT_FOUND")
        is_auth, store, _rep_svc, scope, user_id = ctx
        limited = _read_rate_limit(request, user_id)
        if limited is not None:
            return limited
        run = store.get_run(scope, run_id)
        if run is None:
            if not is_auth and guest_store().was_queued_run_expired(scope, run_id):
                return error(404, "GUEST_QUEUE_EXPIRED", "排隊等待逾時，請返回設定頁重新開始排班")
            raise NotFound("RUN_NOT_FOUND")
        queue_tier = "AUTHENTICATED" if is_auth else "GUEST"
        queue_ahead: int | None = None
        if run["jobState"] == "QUEUED":
            if is_auth:
                pos = repository().get_queued_position(scope, run["runId"])
                queue_ahead = 0 if pos is None else pos
            else:
                auth_waiting = repository().count_queued_runs()
                guest_pos = guest_store().get_queued_position(scope, run["runId"])
                queue_ahead = auth_waiting + (0 if guest_pos is None else guest_pos)
        return JSONResponse(
            {
                "data": _format_run_view(
                    run,
                    store=store,
                    scope=scope,
                    queue_ahead=queue_ahead,
                    queue_tier=queue_tier,
                )
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/runs/{run_id}/report")
    def create_or_get_run_report(
        request: Request,
        run_id: UUID,
        body: CreateReportRequest | None = None,
    ):
        ctx = resolve_run_context(request)
        if ctx is None:
            limited = _write_rate_limit(request, None)
            if limited is not None:
                return limited
            raise NotFound("RUN_NOT_FOUND")
        _is_auth, _store, rep_svc, scope, user_id = ctx
        limited = _write_rate_limit(request, user_id)
        if limited is not None:
            return limited
        template_version = body.template_version if body is not None else DEFAULT_REPORT_TEMPLATE_VERSION
        try:
            report = rep_svc.ensure_report_for_run(scope, run_id, template_version=template_version)
        except (Conflict, NotFound):
            raise
        except ValueError as exc:
            return error(422, "INVALID_REPORT_REQUEST", str(exc))
        summary = _format_report_summary(report)
        if report["htmlState"] == "READY":
            return JSONResponse({"data": summary}, status_code=200, headers={"Cache-Control": "no-store"})
        if report["htmlState"] in ("PENDING", "BUILDING"):
            return JSONResponse({"data": summary}, status_code=202, headers={"Cache-Control": "no-store"})
        return error(409, "REPORT_NOT_READY", "網頁報告產生失敗，請呼叫重試以從凍結快照重建", [summary])

    @app.post("/api/reports/{report_id}/retry")
    def retry_report(
        request: Request,
        report_id: UUID,
        body: RetryReportRequest | None = None,
    ):
        ctx = resolve_run_context(request)
        if ctx is None:
            limited = _write_rate_limit(request, None)
            if limited is not None:
                return limited
            raise NotFound("REPORT_NOT_FOUND")
        _is_auth, _store, rep_svc, scope, user_id = ctx
        limited = _write_rate_limit(request, user_id)
        if limited is not None:
            return limited
        artifacts = tuple(body.artifacts) if body is not None else ("html",)
        try:
            report = rep_svc.retry_report_artifacts(scope, report_id, artifacts=artifacts)
        except (Conflict, NotFound):
            raise
        except ValueError as exc:
            return error(422, "INVALID_REPORT_REQUEST", str(exc))
        summary = _format_report_summary(report)
        if report["htmlState"] == "READY":
            return JSONResponse({"data": summary}, status_code=200, headers={"Cache-Control": "no-store"})
        if report["htmlState"] in ("PENDING", "BUILDING"):
            return JSONResponse({"data": summary}, status_code=202, headers={"Cache-Control": "no-store"})
        return error(409, "REPORT_NOT_READY", "網頁報告重試失敗，請查看錯誤詳情", [summary])

    @app.get("/api/reports/{report_id}")
    def get_report_html(request: Request, report_id: UUID):
        ctx = resolve_run_context(request)
        if ctx is None:
            limited = _read_rate_limit(request, None)
            if limited is not None:
                return limited
            raise NotFound("REPORT_NOT_FOUND")
        _is_auth, store, _rep_svc, scope, user_id = ctx
        limited = _read_rate_limit(request, user_id)
        if limited is not None:
            return limited
        report = store.get_report(scope, report_id, include_html=True)
        if report is None:
            raise NotFound("REPORT_NOT_FOUND")
        if report["htmlState"] == "READY" and report.get("html"):
            return HTMLResponse(
                content=report["html"],
                status_code=200,
                headers={
                    "Cache-Control": "no-store",
                    "X-Content-Type-Options": "nosniff",
                    "Content-Security-Policy": REPORT_HTML_HEADER_CSP,
                },
            )
        if report["htmlState"] == "FAILED":
            details = [report["error"]["html"]] if isinstance(report.get("error"), dict) and "html" in report["error"] else []
            return error(409, "REPORT_NOT_READY", "網頁報告產生失敗，請重試", details)
        return JSONResponse(
            {"data": _format_report_summary(report)},
            status_code=202,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/reports/{report_id}/pdf")
    def get_report_pdf(report_id: UUID):
        return error(
            410,
            "SERVER_PDF_REMOVED",
            "伺服器端 PDF 渲染已移除，請改用網頁報告列印／另存 PDF",
            [{"printUrl": f"/api/reports/{report_id}?print=1"}],
        )

    @app.post("/api/reports/{report_id}/deliveries", status_code=202)
    async def create_report_delivery(
        request: Request,
        report_id: UUID,
        idempotency_key: Annotated[str | None, Header()] = None,
    ):
        if not email_enabled:
            return error(403, "FEATURE_DISABLED", "郵件寄送功能目前未開放")
        session = await run_in_threadpool(auth_service().resolve_session, request.cookies.get(SESSION_COOKIE_NAME))
        if session is None:
            limited = _write_rate_limit(request, None)
            if limited is not None:
                return limited
            return error(401, "AUTH_REQUIRED", "請先使用 Google 帳號登入後再寄送報告")
        request.state.auth_mode = "account"
        request.state.workspace_id = session["workspaceId"]
        limited = _write_rate_limit(request, session["userId"])
        if limited is not None:
            return limited
        if not idempotency_key or not idempotency_key.strip():
            return error(422, "INVALID_IDEMPOTENCY_KEY", "Idempotency-Key 不可為空白")
        try:
            raw_json = await request.json()
            body = CreateDeliveryRequest.model_validate(raw_json)
        except PydanticValidationError as exc:
            details = [{"path": ".".join(map(str, item["loc"])), "message": item["msg"]} for item in exc.errors()]
            return error(422, "INVALID_CONFIGURATION", "請檢查輸入設定", details)
        except (ValueError, UnicodeDecodeError):
            return error(422, "INVALID_CONFIGURATION", "請檢查輸入設定")
        scope = session["workspaceId"]
        try:
            receipt = await run_in_threadpool(
                lambda: deliveries().create_and_dispatch(
                    scope,
                    report_id,
                    recipient=body.recipient,
                    idempotency_key=idempotency_key,
                )
            )
        except Conflict as exc:
            if exc.code == "MAIL_NOT_CONFIGURED":
                return error(409, "MAIL_NOT_CONFIGURED", "尚未設定 SMTP 郵件伺服器，仍可檢視網頁報告並列印／另存 PDF")
            if exc.code == "REPORT_NOT_READY":
                return error(409, "REPORT_NOT_READY", "本版網頁報告尚未就緒，請稍後再寄送")
            raise
        except NotFound:
            raise
        except ValueError as exc:
            return error(422, "INVALID_RECIPIENT", str(exc))
        return JSONResponse(
            {"data": _format_delivery_view(receipt)},
            status_code=202,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/reports/{report_id}/deliveries")
    def list_report_deliveries(request: Request, report_id: UUID):
        if not email_enabled:
            return error(403, "FEATURE_DISABLED", "郵件寄送功能目前未開放")
        session = resolve_auth_session(request)
        if session is None:
            limited = _read_rate_limit(request, None)
            if limited is not None:
                return limited
            return error(401, "AUTH_REQUIRED", "請先使用 Google 帳號登入")
        limited = _read_rate_limit(request, session["userId"])
        if limited is not None:
            return limited
        repo = repository()
        scope = session["workspaceId"]
        if repo.get_report(scope, report_id) is None:
            raise NotFound("REPORT_NOT_FOUND")
        items = [_format_delivery_view(d) for d in repo.list_deliveries(scope, report_id)]
        return JSONResponse({"data": {"items": items}}, headers={"Cache-Control": "no-store"})

    @app.get("/api/deliveries/{delivery_id}")
    def get_delivery(request: Request, delivery_id: UUID):
        if not email_enabled:
            return error(403, "FEATURE_DISABLED", "郵件寄送功能目前未開放")
        session = resolve_auth_session(request)
        if session is None:
            limited = _read_rate_limit(request, None)
            if limited is not None:
                return limited
            return error(401, "AUTH_REQUIRED", "請先使用 Google 帳號登入")
        limited = _read_rate_limit(request, session["userId"])
        if limited is not None:
            return limited
        repo = repository()
        scope = session["workspaceId"]
        item = repo.get_delivery(scope, delivery_id)
        if item is None:
            raise NotFound("DELIVERY_NOT_FOUND")
        return JSONResponse({"data": _format_delivery_view(item)}, headers={"Cache-Control": "no-store"})

    web_dist = cfg.web_dist_dir
    index_html = web_dist / "index.html"

    @app.get("/settings", include_in_schema=False)
    def settings():
        return FileResponse(index_html)

    @app.get("/runs", include_in_schema=False)
    @app.get("/runs/{run_id}", include_in_schema=False)
    def runs_page(run_id: str | None = None):
        return FileResponse(index_html)

    @app.get("/schedules", include_in_schema=False)
    @app.get("/schedules/{run_id}", include_in_schema=False)
    def schedules_page(run_id: str | None = None):
        return FileResponse(index_html)

    @app.get("/staffing-guide", include_in_schema=False)
    def staffing_guide_page():
        return FileResponse(index_html)

    @app.get("/privacy", include_in_schema=False)
    def privacy_page():
        return FileResponse(index_html)

    @app.get("/terms", include_in_schema=False)
    def terms_page():
        return FileResponse(index_html)

    app.mount("/", StaticFiles(directory=web_dist, html=True, check_dir=False), name="web")
    return app


_default_app: FastAPI | None = None


def __getattr__(name: str) -> Any:
    global _default_app
    if name == "app":
        if _default_app is None:
            _default_app = create_app()
        return _default_app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
