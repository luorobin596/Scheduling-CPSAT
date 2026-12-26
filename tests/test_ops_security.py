"""Security, proxy, CSP, origin fail-closed, structured logging, Sentry scrubbing, and health probe tests."""

from __future__ import annotations

import json
import logging
from uuid import uuid4

import httpx
import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from scheduling.api import create_app
from scheduling.auth import FakeGoogleOAuthClient, GoogleUserInfo, SESSION_COOKIE_NAME
from scheduling.config import load_config
from scheduling.ops import MAIN_SITE_CSP, scrub_sentry_event
from scheduling.reporting import REPORT_HTML_CSP
from scheduling.repository import Repository
from tests.conftest import authenticated_client
from tests.test_browse_version_schedules import _make_schedule_month_config
from tests.test_render_version_reports import _publish_solved_run


def test_config_validation_and_cookie_secure_precedence():
    cfg_legacy = load_config({"COOKIE_SECURE": "true"})
    assert cfg_legacy.cookie_secure is True

    cfg_override = load_config({"COOKIE_SECURE": "true", "SCHEDULING_COOKIE_SECURE": "0"})
    assert cfg_override.cookie_secure is False

    cfg_default = load_config({})
    assert cfg_default.cookie_secure is None
    assert cfg_default.email_delivery_enabled is False
    assert cfg_default.trusted_proxies == ()

    with pytest.raises(ValueError, match="wildcard"):
        load_config({"SCHEDULING_TRUSTED_PROXIES": "127.0.0.1/32, *"})

    with pytest.raises(ValueError, match="SCHEDULING_SESSION_SECRET"):
        load_config({"SCHEDULING_PUBLIC_ORIGIN": "https://clinic.example.com"})

    cfg_prod = load_config(
        {
            "SCHEDULING_PUBLIC_ORIGIN": "https://clinic.example.com/",
            "SCHEDULING_SESSION_SECRET": "super-secret-value-at-least-16-chars",
            "SCHEDULING_TRUSTED_PROXIES": "10.0.0.0/8, 172.16.0.0/12",
            "SCHEDULING_TRUST_CF_HEADER": "1",
        }
    )
    assert cfg_prod.public_origin == "https://clinic.example.com"
    assert cfg_prod.trust_cf_header is True
    assert len(cfg_prod.trusted_proxies) == 2


@pytest.mark.anyio
async def test_trusted_proxy_right_to_left_xff_cf_header_and_no_forwarded_host(tmp_path):
    cfg = load_config(
        {
            "SCHEDULING_PUBLIC_ORIGIN": "https://app.clinic.tw",
            "SCHEDULING_SESSION_SECRET": "secret-key-for-proxy-tests-1234",
            "SCHEDULING_TRUSTED_PROXIES": "10.0.0.0/8, 172.16.0.0/12",
            "SCHEDULING_TRUST_CF_HEADER": "0",
        }
    )
    fake_oauth = FakeGoogleOAuthClient()
    app = create_app(tmp_path / "proxy.sqlite3", start_executor=False, oauth_client=fake_oauth, config=cfg)

    from fastapi import Request

    seen_client_ips: list[str] = []

    @app.get("/_test/ip")
    def _echo_ip(request: Request):
        ip = getattr(request.state, "client_ip", "")
        seen_client_ips.append(ip)
        return {"clientIp": ip, "scheme": request.url.scheme}

    app.router.routes.insert(0, app.router.routes.pop())

    # 1. Untrusted peer spoofing X-Forwarded-For / Proto / CF-Connecting-IP is completely ignored
    t_untrusted = httpx.ASGITransport(app=app, client=("203.0.113.50", 12345))
    async with httpx.AsyncClient(transport=t_untrusted, base_url="http://app.clinic.tw") as c_untrusted:
        r = await c_untrusted.get(
            "/_test/ip",
            headers={
                "X-Forwarded-For": "1.2.3.4",
                "X-Forwarded-Proto": "https",
                "CF-Connecting-IP": "5.6.7.8",
            },
        )
        assert r.status_code == 200
        assert r.json() == {"clientIp": "203.0.113.50", "scheme": "http"}
        assert "strict-transport-security" not in r.headers

    # 2. Trusted proxy peer strips trusted CIDRs right-to-left from XFF; ignores CF header when flag=0
    t_trusted = httpx.ASGITransport(app=app, client=("172.16.0.5", 443))
    async with httpx.AsyncClient(transport=t_trusted, base_url="http://app.clinic.tw") as c_trusted:
        r = await c_trusted.get(
            "/_test/ip",
            headers={
                "X-Forwarded-For": "9.9.9.9, 198.51.100.77, 10.0.0.2",
                "X-Forwarded-Proto": "https",
                "CF-Connecting-IP": "8.8.8.8",
            },
        )
        assert r.status_code == 200
        assert r.json() == {"clientIp": "198.51.100.77", "scheme": "https"}
        assert r.headers.get("strict-transport-security") == "max-age=31536000; includeSubDomains"

        # Dynamic X-Forwarded-Host must NOT alter OAuth redirect_uri
        login_resp = await c_trusted.get(
            "/api/auth/google/login",
            headers={"X-Forwarded-Host": "evil.attacker.example", "Host": "evil.attacker.example"},
            follow_redirects=False,
        )
        assert login_resp.status_code == 302
        assert "https://app.clinic.tw/api/auth/google/callback" in login_resp.headers["location"]
        assert "evil.attacker.example" not in login_resp.headers["location"]

    # 3. Trusted proxy honors CF-Connecting-IP ONLY when SCHEDULING_TRUST_CF_HEADER=1
    cfg_cf = load_config(
        {
            "SCHEDULING_PUBLIC_ORIGIN": "https://app.clinic.tw",
            "SCHEDULING_SESSION_SECRET": "secret-key-for-proxy-tests-1234",
            "SCHEDULING_TRUSTED_PROXIES": "172.16.0.0/12",
            "SCHEDULING_TRUST_CF_HEADER": "1",
        }
    )
    app_cf = create_app(tmp_path / "proxy_cf.sqlite3", start_executor=False, config=cfg_cf)

    @app_cf.get("/_test/ip")
    def _echo_ip_cf(request: Request):
        return {"clientIp": getattr(request.state, "client_ip", "")}

    app_cf.router.routes.insert(0, app_cf.router.routes.pop())

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_cf, client=("172.16.0.5", 443)),
        base_url="http://app.clinic.tw",
    ) as c_cf:
        r_cf = await c_cf.get(
            "/_test/ip",
            headers={"X-Forwarded-For": "198.51.100.77", "CF-Connecting-IP": "203.0.113.9"},
        )
        assert r_cf.json() == {"clientIp": "203.0.113.9"}


def test_security_headers_report_csp_and_static_asset_cache(tmp_path):
    db_path = tmp_path / "headers.sqlite3"
    app = create_app(db_path, start_executor=False)
    repo = Repository(db_path)
    scope = repo.workspace()
    cfg = _make_schedule_month_config(month="2028-06", staff1_name="林標頭測試", mon_a_target=2)
    _, run_done = _publish_solved_run(repo, scope, cfg, seed=1)

    with authenticated_client(app) as client:
        # 1. Main site endpoint gets MAIN_SITE_CSP and full security headers
        me_resp = client.get("/api/auth/me")
        assert me_resp.status_code == 200
        assert me_resp.headers["x-content-type-options"] == "nosniff"
        assert me_resp.headers["x-frame-options"] == "DENY"
        assert me_resp.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert "camera=()" in me_resp.headers["permissions-policy"]
        assert me_resp.headers["content-security-policy"] == MAIN_SITE_CSP

        # 2. Report HTML preserves hardened REPORT_HTML_CSP (not overwritten by MAIN_SITE_CSP)
        rep = client.post(f"/api/runs/{run_done['runId']}/report").json()["data"]
        html_resp = client.get(f"/api/reports/{rep['reportId']}")
        assert html_resp.status_code == 200
        csp = html_resp.headers["content-security-policy"]
        assert csp == REPORT_HTML_CSP
        assert "frame-ancestors 'none'" in csp
        assert "base-uri 'none'" in csp
        assert "form-action 'none'" in csp

        # 3. Vite hashed assets get immutable 1-year Cache-Control
        from pathlib import Path

        assets_dir = Path(__file__).resolve().parents[1] / "web/dist/assets"
        asset_files = list(assets_dir.glob("*.js"))
        if asset_files:
            asset_resp = client.get(f"/assets/{asset_files[0].name}")
            assert asset_resp.status_code == 200
            assert asset_resp.headers["cache-control"] == "public, max-age=31536000, immutable"


@pytest.mark.anyio
async def test_fail_closed_origin_protection(tmp_path):
    from tests.conftest import bind_session_for_workspace

    db_path = tmp_path / "origin.sqlite3"
    app = create_app(db_path, start_executor=False)
    token = bind_session_for_workspace(db_path)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://testserver",
        cookies={SESSION_COOKIE_NAME: token},
    ) as c_cookie:
        # Missing Origin & Referer on cookie-bearing write -> FAIL CLOSED 403
        r_missing = await c_cookie.post("/api/auth/logout")
        assert r_missing.status_code == 403
        assert r_missing.json()["error"]["code"] == "ORIGIN_FORBIDDEN"

        # Origin: null -> 403
        r_null = await c_cookie.post("/api/auth/logout", headers={"Origin": "null"})
        assert r_null.status_code == 403
        assert r_null.json()["error"]["code"] == "ORIGIN_FORBIDDEN"

        # Cross-origin -> 403
        r_evil = await c_cookie.post("/api/auth/logout", headers={"Origin": "https://evil.example"})
        assert r_evil.status_code == 403
        assert r_evil.json()["error"]["code"] == "ORIGIN_FORBIDDEN"

        # Sec-Fetch-Site: cross-site and same-site -> 403
        for sfs in ("cross-site", "same-site"):
            r_sfs = await c_cookie.post(
                "/api/auth/logout",
                headers={"Origin": "http://testserver", "Sec-Fetch-Site": sfs},
            )
            assert r_sfs.status_code == 403
            assert r_sfs.json()["error"]["code"] == "ORIGIN_FORBIDDEN"

        # Valid same-origin Origin passes
        r_ok = await c_cookie.post(
            "/api/auth/logout",
            headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"},
        )
        assert r_ok.status_code == 200

    # Guest write without cookie: missing Origin allowed, cross-origin rejected
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c_guest:
        r_guest_ok = await c_guest.post("/api/guest/session/clear", json={"guestSessionId": str(uuid4())})
        assert r_guest_ok.status_code == 200

        r_guest_evil = await c_guest.post(
            "/api/guest/session/clear",
            headers={"Origin": "https://evil.example"},
            json={"guestSessionId": str(uuid4())},
        )
        assert r_guest_evil.status_code == 403
        assert r_guest_evil.json()["error"]["code"] == "ORIGIN_FORBIDDEN"


def test_request_id_sanitization_deidentified_json_logs_and_sentry_scrubber(tmp_path, caplog):
    app = create_app(tmp_path / "logging.sqlite3", start_executor=False)
    caplog.set_level(logging.INFO, logger="scheduling.http")

    with TestClient(app) as client:
        valid_id = "req_abc-123.45"
        r1 = client.get(f"/api/runs/{uuid4()}?code=SECRET_OAUTH_CODE&state=SECRET_STATE", headers={"X-Request-Id": valid_id})
        assert r1.headers["x-request-id"] == valid_id

        r2 = client.get("/healthz", headers={"X-Request-Id": "bad id!<>/" + "x" * 80})
        replaced_id = r2.headers["x-request-id"]
        assert replaced_id != ""
        assert "bad" not in replaced_id

    logs = [json.loads(rec.message) for rec in caplog.records if rec.name == "scheduling.http"]
    assert len(logs) >= 2
    run_log = next(entry for entry in logs if entry["request_id"] == valid_id)
    assert run_log["route"] == "/api/runs/{run_id}"
    serialized = json.dumps(logs)
    assert "SECRET_OAUTH_CODE" not in serialized
    assert "SECRET_STATE" not in serialized

    scrubbed = scrub_sentry_event(
        {
            "request": {
                "url": "https://app.clinic.tw/api/auth/google/callback",
                "cookies": {"scheduling_session": "secret-session"},
                "query_string": "code=abc&state=xyz",
                "data": {"staffName": "王機密"},
                "headers": {
                    "Cookie": "scheduling_session=secret",
                    "Authorization": "Bearer tok",
                    "X-Guest-Session-Id": "guest-123",
                    "User-Agent": "TestBrowser",
                },
            },
            "user": {"id": "u1", "email": "admin@clinic.tw", "ip_address": "1.2.3.4", "username": "doc"},
        }
    )
    assert "cookies" not in scrubbed["request"]
    assert "query_string" not in scrubbed["request"]
    assert "data" not in scrubbed["request"]
    assert list(scrubbed["request"]["headers"].keys()) == ["User-Agent"]
    assert scrubbed["user"] == {"id": "u1"}


def test_health_probes_avoid_db_queries_and_deep_readyz_reports_503_on_failure(tmp_path, monkeypatch):
    app = create_app(tmp_path / "health.sqlite3", start_executor=True)
    with TestClient(app) as client:
        connect_calls = 0
        orig_connect = Repository.connect

        def counting_connect(self):
            nonlocal connect_calls
            connect_calls += 1
            return orig_connect(self)

        monkeypatch.setattr(Repository, "connect", counting_connect)

        # /healthz and default /readyz MUST NOT touch the database (keeps serverless DB sleeping)
        h = client.get("/healthz")
        assert h.status_code == 200
        assert h.json() == {"status": "ok"}

        r_shallow = client.get("/readyz")
        assert r_shallow.status_code == 200
        assert r_shallow.json()["status"] == "ready"
        assert "database" not in r_shallow.json()["checks"]
        assert connect_calls == 0

        # /readyz?deep=1 executes SELECT 1
        r_deep = client.get("/readyz?deep=1")
        assert r_deep.status_code == 200
        assert r_deep.json()["checks"]["database"] == "ok"
        assert connect_calls >= 1

        # Simulate DB failure on deep readiness -> 503
        def broken_ping(self):
            raise RuntimeError("db offline")

        monkeypatch.setattr(Repository, "ping", broken_ping)
        r_fail = client.get("/readyz?deep=1")
        assert r_fail.status_code == 503
        assert r_fail.json()["status"] == "not_ready"
        assert r_fail.json()["checks"]["database"] == "error"

        # Simulate dead executor -> 503 even on shallow /readyz
        monkeypatch.setattr(app.state.executor, "is_alive", lambda: False)
        r_exec_down = client.get("/readyz")
        assert r_exec_down.status_code == 503
        assert r_exec_down.json()["checks"]["executor"] == "down"
