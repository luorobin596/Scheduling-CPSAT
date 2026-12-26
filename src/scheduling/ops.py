"""Pure ASGI operational middlewares: trusted proxy resolution, security headers, fail-closed origin check, structured JSON request logging, and optional scrubbed Sentry."""

from __future__ import annotations

from collections.abc import Iterable, MutableMapping
from http.cookies import SimpleCookie
import ipaddress
import json
import logging
import re
from time import monotonic
from typing import Any
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .auth import SESSION_COOKIE_NAME
from .config import AppConfig, IPNetwork, normalize_origin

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
        return ipaddress.ip_address(candidate)
    except ValueError:
        return None


def _is_trusted(addr: ipaddress.IPv4Address | ipaddress.IPv6Address | None, networks: Iterable[IPNetwork]) -> bool:
    if addr is None:
        return False
    return any(addr in net for net in networks)


def _has_session_cookie(cookie_header: str | None) -> bool:
    if not cookie_header:
        return False
    jar = SimpleCookie()
    try:
        jar.load(cookie_header)
    except Exception:
        # Fallback simple split in case of unrelated malformed cookies
        for chunk in cookie_header.split(";"):
            if "=" not in chunk:
                continue
            name, value = chunk.split("=", 1)
            if name.strip() == SESSION_COOKIE_NAME and value.strip():
                return True
        return False
    morsel = jar.get(SESSION_COOKIE_NAME)
    return bool(morsel is not None and morsel.value)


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
            xfp = (headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip().lower()
            if xfp in ("http", "https"):
                scope = dict(scope)
                scope["scheme"] = xfp

            cf_ip = _parse_ip(headers.get("cf-connecting-ip")) if self.trust_cf_header else None
            if cf_ip is not None:
                resolved_client_ip = str(cf_ip)
            else:
                xff = headers.get("x-forwarded-for") or ""
                if xff.strip():
                    entries = [part.strip() for part in xff.split(",") if part.strip()]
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


class SecurityAndObservabilityMiddleware:
    """Applies fail-closed same-origin protection, security headers, static caching, request IDs, and de-identified JSON logs."""

    def __init__(self, app: ASGIApp, *, config: AppConfig) -> None:
        self.app = app
        self.config = config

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

        host = headers.get("host")
        scheme = scope.get("scheme") or "http"
        if host:
            own_origin = normalize_origin(f"{scheme}://{host}")
            if own_origin:
                allowed.add(own_origin)

        referer_raw = headers.get("referer")
        has_session = _has_session_cookie(headers.get("cookie"))

        if origin_raw is not None:
            normalized = normalize_origin(origin_raw)
            return normalized is not None and normalized in allowed
        if referer_raw is not None:
            normalized = normalize_origin(referer_raw)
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

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                resp_headers = MutableHeaders(scope=message)
                resp_headers["X-Request-Id"] = request_id
                resp_headers.setdefault("X-Content-Type-Options", "nosniff")
                resp_headers.setdefault("X-Frame-Options", "DENY")
                resp_headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
                resp_headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
                resp_headers.setdefault("Content-Security-Policy", MAIN_SITE_CSP)
                if is_https:
                    resp_headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
                if path.startswith("/assets/") and status_code == 200:
                    resp_headers["Cache-Control"] = "public, max-age=31536000, immutable"
            await send(message)

        try:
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
                    await resp(scope, receive, send_wrapper)
                    return

            await self.app(scope, receive, send_wrapper)
        finally:
            route_obj = scope.get("route")
            route_template = getattr(route_obj, "path", None) or path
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


def scrub_sentry_event(event: MutableMapping[str, Any], _hint: Any = None) -> MutableMapping[str, Any]:
    """Strip cookies, auth tokens, query strings, bodies, and user emails from Sentry events."""
    req = event.get("request")
    if isinstance(req, MutableMapping):
        req.pop("cookies", None)
        req.pop("query_string", None)
        req.pop("data", None)
        req_headers = req.get("headers")
        if isinstance(req_headers, MutableMapping):
            for key in list(req_headers.keys()):
                if str(key).lower() in _SCRUBBED_HEADERS:
                    del req_headers[key]

    user = event.get("user")
    if isinstance(user, MutableMapping):
        user.pop("email", None)
        user.pop("ip_address", None)
        user.pop("username", None)
    return event


def init_sentry_if_configured(sentry_dsn: str | None) -> bool:
    """Initialize Sentry SDK strictly without PII or local variables when configured and installed."""
    if not sentry_dsn:
        return False
    try:
        import sentry_sdk  # type: ignore[import-not-found]
    except ImportError:
        return False
    sentry_sdk.init(
        dsn=sentry_dsn,
        send_default_pii=False,
        include_local_variables=False,
        before_send=scrub_sentry_event,
    )
    return True
