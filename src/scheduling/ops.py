"""Pure ASGI operational middlewares: trusted proxy resolution, security headers, fail-closed origin check, structured JSON request logging, and optional scrubbed Sentry."""

from __future__ import annotations

from collections.abc import Iterable, MutableMapping
import ipaddress
import json
import logging
import re
from time import monotonic
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import cookie_parser
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .auth import SESSION_COOKIE_NAME
from .config import AppConfig, IPNetwork, extract_origin_from_url, normalize_origin

http_logger = logging.getLogger("scheduling.http")

MAIN_SITE_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; connect-src 'self'; "
    "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_SCRUBBED_HEADERS = frozenset({"cookie", "set-cookie", "authorization", "x-guest-session-id"})


def _parse_ip(raw: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if not raw:
        return None
    candidate = raw.strip()
    if not candidate:
        return None
    try:
        addr = ipaddress.ip_address(candidate)
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    return addr


def _is_trusted(addr: ipaddress.IPv4Address | ipaddress.IPv6Address | None, networks: Iterable[IPNetwork]) -> bool:
    if addr is None:
        return False
    return any(addr in net for net in networks)


def _has_session_cookie(headers: Headers) -> bool:
    raw_cookies = headers.getlist("cookie")
    if not raw_cookies:
        return False
    combined = "; ".join(raw_cookies)
    parsed = cookie_parser(combined)
    return bool(parsed.get(SESSION_COOKIE_NAME))


class TrustedProxyMiddleware:
    """Pure ASGI middleware resolving scheme and client IP solely from explicitly trusted CIDR proxies.

    Never reads or trusts dynamic X-Forwarded-Host headers.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        trusted_proxies: tuple[IPNetwork, ...] = (),
        trust_cf_header: bool = False,
    ) -> None:
        self.app = app
        self.trusted_proxies = trusted_proxies
        self.trust_cf_header = trust_cf_header

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        client = scope.get("client")
        peer_raw = client[0] if client and len(client) >= 1 else ""
        peer_ip = _parse_ip(peer_raw)
        resolved_client_ip = str(peer_ip) if peer_ip is not None else peer_raw

        if self.trusted_proxies and _is_trusted(peer_ip, self.trusted_proxies):
            headers = Headers(scope=scope)
            xfp_raw = ",".join(headers.getlist("x-forwarded-proto"))
            xfp_entries = [part.strip().lower() for part in xfp_raw.split(",") if part.strip()]
            if xfp_entries and xfp_entries[-1] in ("http", "https"):
                scope = dict(scope)
                scope["scheme"] = xfp_entries[-1]

            cf_ip = _parse_ip(headers.get("cf-connecting-ip")) if self.trust_cf_header else None
            if cf_ip is not None:
                resolved_client_ip = str(cf_ip)
            else:
                xff_raw = ",".join(headers.getlist("x-forwarded-for"))
                if xff_raw.strip():
                    entries = [part.strip() for part in xff_raw.split(",") if part.strip()]
                    for entry in reversed(entries):
                        parsed = _parse_ip(entry)
                        if parsed is None:
                            break
                        if not _is_trusted(parsed, self.trusted_proxies):
                            resolved_client_ip = str(parsed)
                            break

        state = scope.setdefault("state", {})
        state["client_ip"] = resolved_client_ip
        await self.app(scope, receive, send)


class RequestBodyTooLarge(Exception):
    """Raised by the ASGI receive wrapper when incoming request bytes exceed max_body_bytes."""

    def __init__(self, max_bytes: int) -> None:
        super().__init__(f"Request body exceeds {max_bytes} bytes")
        self.max_bytes = max_bytes


def body_too_large_response(max_bytes: int) -> JSONResponse:
    kb = max(1, max_bytes // 1024)
    return JSONResponse(
        {
            "error": {
                "code": "CONTENT_TOO_LARGE",
                "message": f"請求內容大小超過系統上限（{kb} KB），請精簡設定後重試",
                "details": [{"maxBytes": max_bytes}],
            }
        },
        status_code=413,
        headers={"Cache-Control": "no-store"},
    )


class SecurityAndObservabilityMiddleware:
    """Applies fail-closed same-origin protection, body-size cap, security headers, static caching, request IDs, and de-identified JSON logs."""

    def __init__(self, app: ASGIApp, *, config: AppConfig) -> None:
        self.app = app
        self.config = config
        self.csp = MAIN_SITE_CSP
        if config.turnstile_site_key:
            self.csp = MAIN_SITE_CSP.replace(
                "script-src 'self';",
                "script-src 'self' https://challenges.cloudflare.com; frame-src https://challenges.cloudflare.com;",
            )

    def _is_origin_allowed(self, scope: Scope, headers: Headers) -> bool:
        sec_fetch_site = headers.get("sec-fetch-site")
        if sec_fetch_site is not None and sec_fetch_site.strip().lower() != "same-origin":
            return False

        origin_raw = headers.get("origin")
        if origin_raw is not None and origin_raw.strip().lower() == "null":
            return False

        allowed: set[str] = set(self.config.allowed_origins)
        if self.config.public_origin:
            allowed.add(self.config.public_origin)

        # Only fall back to dynamic Host header when no static origin allowlist is configured (local dev).
        if not allowed:
            host = headers.get("host")
            scheme = scope.get("scheme") or "http"
            if host:
                own_origin = normalize_origin(f"{scheme}://{host}")
                if own_origin:
                    allowed.add(own_origin)

        referer_raw = headers.get("referer")
        has_session = _has_session_cookie(headers)

        if origin_raw is not None:
            normalized = normalize_origin(origin_raw)
            return normalized is not None and normalized in allowed
        if referer_raw is not None:
            normalized = extract_origin_from_url(referer_raw)
            return normalized is not None and normalized in allowed
        # Fail-closed for cookie-bearing writes lacking both Origin and Referer.
        return not has_session

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start = monotonic()
        headers = Headers(scope=scope)
        incoming_req_id = (headers.get("x-request-id") or "").strip()
        request_id = incoming_req_id if REQUEST_ID_RE.match(incoming_req_id) else str(uuid4())

        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        state.setdefault("auth_mode", "anonymous")
        state.setdefault("workspace_id", None)

        method = scope.get("method", "").upper()
        path = scope.get("path", "")
        is_https = scope.get("scheme") == "https"
        status_code = 500
        response_started = False

        max_body_bytes = self.config.max_body_bytes
        bytes_received = 0
        body_too_large = False

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code, response_started
            if body_too_large:
                return
            if message["type"] == "http.response.start":
                response_started = True
                status_code = int(message["status"])
                resp_headers = MutableHeaders(scope=message)
                resp_headers["X-Request-Id"] = request_id
                resp_headers.setdefault("X-Content-Type-Options", "nosniff")
                resp_headers.setdefault("X-Frame-Options", "DENY")
                resp_headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
                resp_headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
                resp_headers.setdefault("Content-Security-Policy", self.csp)
                if is_https:
                    resp_headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
                if path.startswith("/assets/") and status_code == 200:
                    resp_headers["Cache-Control"] = "public, max-age=31536000, immutable"
            await send(message)

        async def send_error_wrapper(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = int(message["status"])
                resp_headers = MutableHeaders(scope=message)
                resp_headers["X-Request-Id"] = request_id
                resp_headers.setdefault("X-Content-Type-Options", "nosniff")
                resp_headers.setdefault("X-Frame-Options", "DENY")
                resp_headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
                resp_headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
                resp_headers.setdefault("Content-Security-Policy", self.csp)
                if is_https:
                    resp_headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
            await send(message)

        async def limited_receive() -> Message:
            nonlocal bytes_received, body_too_large
            message = await receive()
            if message["type"] == "http.request":
                chunk = message.get("body", b"")
                if chunk:
                    bytes_received += len(chunk)
                    if bytes_received > max_body_bytes:
                        body_too_large = True
                        raise RequestBodyTooLarge(max_body_bytes)
            return message

        try:
            content_length_raw = headers.get("content-length")
            if content_length_raw is not None:
                try:
                    content_length = int(content_length_raw.strip())
                except ValueError:
                    content_length = -1
                if content_length > max_body_bytes:
                    resp = body_too_large_response(max_body_bytes)
                    await resp(scope, receive, send_error_wrapper)
                    return

            if method in _STATE_CHANGING_METHODS and path.startswith("/api/"):
                if not self._is_origin_allowed(scope, headers):
                    resp = JSONResponse(
                        {
                            "error": {
                                "code": "ORIGIN_FORBIDDEN",
                                "message": "跨站或未驗證來源的寫入請求已遭拒絕",
                                "details": [],
                            }
                        },
                        status_code=403,
                        headers={"Cache-Control": "no-store"},
                    )
                    await resp(scope, receive, send_error_wrapper)
                    return

            await self.app(scope, limited_receive, send_wrapper)
            if body_too_large and not response_started:
                resp = body_too_large_response(max_body_bytes)
                await resp(scope, receive, send_error_wrapper)
        except RequestBodyTooLarge as exc:
            if not response_started:
                resp = body_too_large_response(exc.max_bytes)
                await resp(scope, receive, send_error_wrapper)
            else:
                raise
        except Exception as exc:
            logging.getLogger(__name__).error(
                "Unhandled exception (%s) for request_id=%s",
                type(exc).__name__,
                request_id,
            )
            if not response_started:
                resp = JSONResponse(
                    {
                        "error": {
                            "code": "INTERNAL_ERROR",
                            "message": "伺服器發生非預期錯誤",
                            "details": [],
                        }
                    },
                    status_code=500,
                    headers={"Cache-Control": "no-store"},
                )
                await resp(scope, receive, send_error_wrapper)
            else:
                raise
        finally:
            route_obj = scope.get("route")
            route_path = getattr(route_obj, "path", None)
            if isinstance(route_path, str) and route_path and route_path != "/":
                route_template = route_path
            elif path.startswith("/assets/"):
                route_template = "/assets/*"
            elif route_path == "/" and path == "/":
                route_template = "/"
            else:
                route_template = "<unmatched>"
            record = {
                "event": "http_request",
                "request_id": request_id,
                "method": method,
                "route": route_template,
                "status": status_code,
                "latency_ms": round((monotonic() - start) * 1000, 2),
                "auth_mode": state.get("auth_mode", "anonymous"),
                "workspace_id": state.get("workspace_id"),
            }
            http_logger.info(json.dumps(record, ensure_ascii=False, separators=(",", ":")))


def _strip_url_query(raw_url: str) -> str:
    try:
        parts = urlsplit(raw_url)
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    except ValueError:
        return "<invalid-url>"


def scrub_sentry_event(event: MutableMapping[str, Any], _hint: Any = None) -> MutableMapping[str, Any]:
    """Strip cookies, auth tokens, query strings, env, bodies, and user PII from Sentry events."""
    req = event.get("request")
    if isinstance(req, MutableMapping):
        raw_url = req.get("url")
        if isinstance(raw_url, str) and raw_url:
            req["url"] = _strip_url_query(raw_url)
        req.pop("cookies", None)
        req.pop("query_string", None)
        req.pop("data", None)
        req.pop("env", None)
        req_headers = req.get("headers")
        if isinstance(req_headers, MutableMapping):
            for key in list(req_headers.keys()):
                if str(key).lower() in _SCRUBBED_HEADERS:
                    del req_headers[key]
        elif isinstance(req_headers, (list, tuple)):
            req["headers"] = [
                pair
                for pair in req_headers
                if not (isinstance(pair, (list, tuple)) and len(pair) >= 1 and str(pair[0]).lower() in _SCRUBBED_HEADERS)
            ]

    user = event.get("user")
    if isinstance(user, MutableMapping):
        user.pop("email", None)
        user.pop("ip_address", None)
        user.pop("username", None)
    return event


def scrub_sentry_breadcrumb(crumb: MutableMapping[str, Any], _hint: Any = None) -> MutableMapping[str, Any]:
    """Strip query strings and sensitive keys from Sentry breadcrumbs."""
    data = crumb.get("data")
    if isinstance(data, MutableMapping):
        for url_key in ("url", "from", "to"):
            val = data.get(url_key)
            if isinstance(val, str) and val:
                data[url_key] = _strip_url_query(val)
        for sensitive in ("cookies", "cookie", "authorization", "query_string", "body", "data"):
            data.pop(sensitive, None)
    return crumb


def init_sentry_if_configured(sentry_dsn: str | None) -> bool:
    """Initialize Sentry SDK strictly without PII or local variables when configured and installed."""
    if not sentry_dsn:
        return False
    try:
        import sentry_sdk  # type: ignore[import-not-found]
    except ImportError:
        logging.getLogger(__name__).warning(
            "SENTRY_DSN is configured, but optional package 'sentry-sdk' is not installed; Sentry reporting is disabled."
        )
        return False
    sentry_sdk.init(
        dsn=sentry_dsn,
        send_default_pii=False,
        include_local_variables=False,
        before_send=scrub_sentry_event,
        before_breadcrumb=scrub_sentry_breadcrumb,
    )
    return True
