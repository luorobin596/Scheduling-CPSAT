"""Security, proxy, CSP, origin fail-closed, structured logging, Sentry scrubbing, and health probe tests."""

from __future__ import annotations

import json
import logging
import threading
from uuid import uuid4

import httpx
import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from scheduling.api import create_app
from scheduling.auth import FakeGoogleOAuthClient, SESSION_COOKIE_NAME
from scheduling.config import load_config
from scheduling.ops import MAIN_SITE_CSP, scrub_sentry_breadcrumb, scrub_sentry_event
from scheduling.reporting import REPORT_HTML_HEADER_CSP
from scheduling.repository import Repository
from tests.conftest import authenticated_client, bind_session_for_workspace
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

    with pytest.raises(ValueError, match="/0"):
        load_config({"SCHEDULING_TRUSTED_PROXIES": "0.0.0.0/0"})

    with pytest.raises(ValueError, match="/0"):
        load_config({"SCHEDULING_TRUSTED_PROXIES": "::/0"})

    with pytest.raises(ValueError, match="SCHEDULING_SESSION_SECRET"):
        load_config({"SCHEDULING_PUBLIC_ORIGIN": "https://clinic.example.com"})

    with pytest.raises(ValueError, match="COOKIE_SECURE"):
        load_config(
            {
                "SCHEDULING_PUBLIC_ORIGIN": "https://app.clinic.tw",
                "SCHEDULING_SESSION_SECRET": "super-secret-value-at-least-16-chars",
                "COOKIE_SECURE": "0",
                "SCHEDULING_SUPPORT_EMAIL": "support@clinic.tw",
            }
        )

    with pytest.raises(ValueError, match="GOOGLE_REDIRECT_URI"):
        load_config(
            {
                "SCHEDULING_PUBLIC_ORIGIN": "https://app.clinic.tw",
                "SCHEDULING_SESSION_SECRET": "super-secret-value-at-least-16-chars",
                "GOOGLE_CLIENT_ID": "cid",
                "GOOGLE_CLIENT_SECRET": "csecret",
                "GOOGLE_REDIRECT_URI": "https://evil.clinic.tw/api/auth/google/callback",
                "SCHEDULING_SUPPORT_EMAIL": "support@clinic.tw",
            }
        )

    with pytest.raises(ValueError, match="SCHEDULING_SUPPORT_EMAIL"):
        load_config(
            {
                "SCHEDULING_PUBLIC_ORIGIN": "https://app.clinic.tw",
                "SCHEDULING_SESSION_SECRET": "super-secret-value-at-least-16-chars",
            }
        )

    with pytest.raises(ValueError, match="SESSION_TTL_SECONDS"):
        load_config({"SESSION_TTL_SECONDS": "١٢٣"})

    with pytest.raises(ValueError, match="SESSION_TTL_SECONDS"):
        load_config({"SESSION_TTL_SECONDS": "10"})

    cfg_prod = load_config(
        {
            "SCHEDULING_PUBLIC_ORIGIN": "https://app.clinic.tw/",
            "SCHEDULING_SESSION_SECRET": "super-secret-value-at-least-16-chars",
            "SCHEDULING_TRUSTED_PROXIES": "10.0.0.0/8, 172.16.0.0/12",
            "SCHEDULING_TRUST_CF_HEADER": "1",
            "SCHEDULING_SUPPORT_EMAIL": "ops@clinic.tw",
            "GOOGLE_CLIENT_ID": "cid",
            "GOOGLE_CLIENT_SECRET": "csecret",
            "GOOGLE_REDIRECT_URI": "https://app.clinic.tw/api/auth/google/callback",
            "SESSION_TTL_SECONDS": "3600",
        }
    )
    assert cfg_prod.public_origin == "https://app.clinic.tw"
    assert cfg_prod.trust_cf_header is True
    assert cfg_prod.support_email == "ops@clinic.tw"
    assert cfg_prod.session_ttl_seconds == 3600
    assert len(cfg_prod.trusted_proxies) == 2


@pytest.mark.anyio
async def test_trusted_proxy_right_to_left_xff_cf_header_and_no_forwarded_host(tmp_path):
    cfg = load_config(
        {
            "SCHEDULING_PUBLIC_ORIGIN": "https://app.clinic.tw",
            "SCHEDULING_SESSION_SECRET": "secret-key-for-proxy-tests-1234",
            "SCHEDULING_TRUSTED_PROXIES": "10.0.0.0/8, 172.16.0.0/12",
            "SCHEDULING_TRUST_CF_HEADER": "0",
            "SCHEDULING_SUPPORT_EMAIL": "ops@clinic.tw",
        }
    )
    fake_oauth = FakeGoogleOAuthClient()
    app = create_app(tmp_path / "proxy.sqlite3", start_executor=False, oauth_client=fake_oauth, config=cfg)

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

    # 2. Trusted proxy peer (including IPv4-mapped IPv6) strips trusted CIDRs right-to-left across multiple XFF headers
    t_trusted = httpx.ASGITransport(app=app, client=("::ffff:172.16.0.5", 443))
    async with httpx.AsyncClient(transport=t_trusted, base_url="http://app.clinic.tw") as c_trusted:
        r = await c_trusted.get(
            "/_test/ip",
            headers=[
                ("X-Forwarded-For", "9.9.9.9, 198.51.100.77"),
                ("X-Forwarded-For", "10.0.0.2"),
                ("X-Forwarded-Proto", "http"),
                ("X-Forwarded-Proto", "https"),
                ("CF-Connecting-IP", "8.8.8.8"),
            ],
        )
        assert r.status_code == 200
        assert r.json() == {"clientIp": "198.51.100.77", "scheme": "https"}
        assert r.headers.get("strict-transport-security") == "max-age=31536000; includeSubDomains"

        # Rightmost X-Forwarded-Proto wins (attacker prepending https cannot spoof an http hop)
        r_http = await c_trusted.get("/_test/ip", headers={"X-Forwarded-Proto": "https, http"})
        assert r_http.json()["scheme"] == "http"
        assert "strict-transport-security" not in r_http.headers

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
            "SCHEDULING_SUPPORT_EMAIL": "ops@clinic.tw",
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

        # 2. Report HTML preserves hardened REPORT_HTML_HEADER_CSP and omits frame-ancestors in <meta>
        rep = client.post(f"/api/runs/{run_done['runId']}/report").json()["data"]
        html_resp = client.get(f"/api/reports/{rep['reportId']}")
        assert html_resp.status_code == 200
        csp = html_resp.headers["content-security-policy"]
        assert csp == REPORT_HTML_HEADER_CSP
        assert "frame-ancestors 'none'" in csp
        assert "base-uri 'none'" in csp
        assert "form-action 'none'" in csp
        assert "frame-ancestors" not in html_resp.text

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

    # Static public_origin blocks dynamic Host pollution, malformed/evil Cookie headers, evil subdomain & userinfo Referer
    cfg_static = load_config(
        {
            "SCHEDULING_PUBLIC_ORIGIN": "https://app.clinic.tw",
            "SCHEDULING_SESSION_SECRET": "secret-key-for-origin-tests-1234",
            "SCHEDULING_SUPPORT_EMAIL": "ops@clinic.tw",
        }
    )
    app_static = create_app(db_path, start_executor=False, config=cfg_static)
    transport_static = httpx.ASGITransport(app=app_static)
    token2 = bind_session_for_workspace(db_path)

    async with httpx.AsyncClient(transport=transport_static, base_url="https://app.clinic.tw") as c_static:
        # Preceding malformed cookie + second Cookie header carrying session must STILL fail closed
        r_split = await c_static.post(
            "/api/auth/logout",
            headers=[
                ("Cookie", 'junk=[broken"value'),
                ("Cookie", f"{SESSION_COOKIE_NAME}={token2}"),
            ],
        )
        assert r_split.status_code == 403
        assert r_split.json()["error"]["code"] == "ORIGIN_FORBIDDEN"

        # Dynamic Host must NOT allow matching Origin when static public_origin is configured
        r_host_pollute = await c_static.post(
            "/api/auth/logout",
            headers={
                "Host": "attacker.example",
                "Origin": "https://attacker.example",
                "Cookie": f"{SESSION_COOKIE_NAME}={token2}",
            },
        )
        assert r_host_pollute.status_code == 403

        # Evil subdomain & userinfo Referer/Origin rejected
        for hdrs in (
            {"Referer": "https://app.clinic.tw.evil.example/settings"},
            {"Referer": "https://app.clinic.tw@evil.example/settings"},
            {"Origin": "https://app.clinic.tw@evil.example"},
            {"Origin": "https://app.clinic.tw/path"},
        ):
            r_bad = await c_static.post(
                "/api/auth/logout",
                headers={**hdrs, "Cookie": f"{SESSION_COOKIE_NAME}={token2}"},
            )
            assert r_bad.status_code == 403, hdrs

        # Valid static Referer passes
        r_ref_ok = await c_static.post(
            "/api/auth/logout",
            headers={
                "Referer": "https://app.clinic.tw/settings?month=2028-01",
                "Cookie": f"{SESSION_COOKIE_NAME}={token2}",
            },
        )
        assert r_ref_ok.status_code == 200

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


def test_request_id_sanitization_deidentified_json_logs_500_headers_and_sentry_scrubber(tmp_path, caplog):
    app = create_app(tmp_path / "logging.sqlite3", start_executor=False)

    @app.get("/_test/boom")
    def _boom():
        raise RuntimeError("boom secret draft")

    app.router.routes.insert(0, app.router.routes.pop())
    caplog.set_level(logging.INFO, logger="scheduling.http")

    with TestClient(app, raise_server_exceptions=False) as client:
        valid_id = "req_abc-123.45"
        r1 = client.get(f"/api/runs/{uuid4()}?code=SECRET_OAUTH_CODE&state=SECRET_STATE", headers={"X-Request-Id": valid_id})
        assert r1.headers["x-request-id"] == valid_id

        r2 = client.get("/healthz", headers={"X-Request-Id": "bad id!<>/" + "x" * 80})
        replaced_id = r2.headers["x-request-id"]
        assert replaced_id != ""
        assert "bad" not in replaced_id

        # Unmatched route logs "<unmatched>" (never raw high-cardinality path)
        r3 = client.get("/definitely-not-a-route/secret-token-12345", headers={"X-Request-Id": "req-unmatched"})
        assert r3.status_code == 404

        # Unhandled 500 still carries security headers + X-Request-Id
        r500 = client.get("/_test/boom", headers={"X-Request-Id": "req-boom-500"})
        assert r500.status_code == 500
        assert r500.headers["x-request-id"] == "req-boom-500"
        assert r500.headers["x-content-type-options"] == "nosniff"
        assert r500.headers["content-security-policy"] == MAIN_SITE_CSP
        assert "boom secret draft" not in r500.text

    logs = [json.loads(rec.message) for rec in caplog.records if rec.name == "scheduling.http"]
    assert len(logs) >= 4
    run_log = next(entry for entry in logs if entry["request_id"] == valid_id)
    assert run_log["route"] == "/api/runs/{run_id}"
    unmatched_log = next(entry for entry in logs if entry["request_id"] == "req-unmatched")
    assert unmatched_log["route"] == "<unmatched>"
    serialized = json.dumps(logs)
    assert "SECRET_OAUTH_CODE" not in serialized
    assert "SECRET_STATE" not in serialized
    assert "secret-token-12345" not in serialized

    scrubbed = scrub_sentry_event(
        {
            "request": {
                "url": "https://app.clinic.tw/api/auth/google/callback?code=SECRET&state=XYZ",
                "cookies": {"scheduling_session": "secret-session"},
                "query_string": "code=abc&state=xyz",
                "data": {"staffName": "王機密"},
                "env": {"SECRET_KEY": "super-secret"},
                "headers": [
                    ["Cookie", "scheduling_session=secret"],
                    ["Authorization", "Bearer tok"],
                    ["X-Guest-Session-Id", "guest-123"],
                    ["User-Agent", "TestBrowser"],
                ],
            },
            "user": {"id": "u1", "email": "admin@clinic.tw", "ip_address": "1.2.3.4", "username": "doc"},
        }
    )
    assert scrubbed["request"]["url"] == "https://app.clinic.tw/api/auth/google/callback"
    assert "cookies" not in scrubbed["request"]
    assert "query_string" not in scrubbed["request"]
    assert "data" not in scrubbed["request"]
    assert "env" not in scrubbed["request"]
    assert scrubbed["request"]["headers"] == [["User-Agent", "TestBrowser"]]
    assert scrubbed["user"] == {"id": "u1"}

    crumb = scrub_sentry_breadcrumb(
        {"data": {"url": "https://app.clinic.tw/cb?code=123", "authorization": "Bearer x"}}
    )
    assert crumb["data"] == {"url": "https://app.clinic.tw/cb"}


def test_create_report_delivery_returns_pydantic_details(tmp_path):
    app = create_app(tmp_path / "deliv_val.sqlite3", start_executor=False, email_delivery_enabled=True)
    with authenticated_client(app) as client:
        resp = client.post(
            f"/api/reports/{uuid4()}/deliveries",
            headers={"Idempotency-Key": "k-1"},
            json={"recipient": ""},
        )
        assert resp.status_code == 422
        body = resp.json()["error"]
        assert body["code"] == "INVALID_CONFIGURATION"
        assert body["details"]
        assert body["details"][0]["path"] == "recipient"


def test_health_probes_avoid_db_queries_and_deep_readyz_reports_503_on_failure(tmp_path, monkeypatch):
    cfg = load_config({"SCHEDULING_READYZ_DEEP_TOKEN": "probe-secret-token"})
    app = create_app(tmp_path / "health.sqlite3", start_executor=True, config=cfg)
    with TestClient(app) as client:
        connect_calls_by_thread: dict[int, int] = {}
        orig_connect = Repository.connect

        def counting_connect(self):
            tid = threading.get_ident()
            connect_calls_by_thread[tid] = connect_calls_by_thread.get(tid, 0) + 1
            return orig_connect(self)

        monkeypatch.setattr(Repository, "connect", counting_connect)

        # /healthz and default /readyz MUST NOT touch the database (ignore background executor thread polling)
        exec_thread_id = app.state.executor._thread.ident
        h = client.get("/healthz")
        assert h.status_code == 200
        assert h.json() == {"status": "ok"}

        r_shallow = client.get("/readyz")
        assert r_shallow.status_code == 200
        assert r_shallow.json()["status"] == "ready"
        assert "database" not in r_shallow.json()["checks"]
        request_thread_calls = sum(cnt for tid, cnt in connect_calls_by_thread.items() if tid != exec_thread_id)
        assert request_thread_calls == 0

        # /readyz?deep=1 enforces optional SCHEDULING_READYZ_DEEP_TOKEN
        assert client.get("/readyz?deep=1").status_code == 403
        r_deep = client.get("/readyz?deep=1", headers={"Authorization": "Bearer probe-secret-token"})
        assert r_deep.status_code == 200
        assert r_deep.json()["checks"]["database"] == "ok"
        after_first_deep = sum(cnt for tid, cnt in connect_calls_by_thread.items() if tid != exec_thread_id)
        assert after_first_deep >= 1

        # Cached for 5s: immediate second deep probe returns cached OK without hitting DB again
        r_deep_cached = client.get("/readyz?deep=1", headers={"X-Readyz-Token": "probe-secret-token"})
        assert r_deep_cached.status_code == 200
        after_cached_deep = sum(cnt for tid, cnt in connect_calls_by_thread.items() if tid != exec_thread_id)
        assert after_cached_deep == after_first_deep

        # Simulate dead executor -> 503 even on shallow /readyz
        monkeypatch.setattr(app.state.executor, "is_alive", lambda: False)
        r_exec_down = client.get("/readyz")
        assert r_exec_down.status_code == 503
        assert r_exec_down.json()["checks"]["executor"] == "down"

    # Separate app instance (fresh deep cache) verifies DB failure -> 503
    app_fail = create_app(tmp_path / "health_fail.sqlite3", start_executor=False)
    monkeypatch.setattr(Repository, "ping", lambda self: (_ for _ in ()).throw(RuntimeError("db offline")))
    with TestClient(app_fail) as client_fail:
        r_fail = client_fail.get("/readyz?deep=1")
        assert r_fail.status_code == 503
        assert r_fail.json()["status"] == "not_ready"
        assert r_fail.json()["checks"]["database"] == "error"


def test_config_postgres_url_validation_and_pooler_direct_requirement():
    # Bad scheme, missing host, invalid port rejected without leaking credentials
    with pytest.raises(ValueError, match="scheme") as exc_scheme:
        load_config({"DATABASE_URL": "mysql://secret_user:top_secret_pw@db.example/app"})
    assert "top_secret_pw" not in str(exc_scheme.value)

    with pytest.raises(ValueError, match="hostname") as exc_host:
        load_config({"DATABASE_URL": "postgresql://secret_user:top_secret_pw@/neondb"})
    assert "top_secret_pw" not in str(exc_host.value)

    with pytest.raises(ValueError, match="port") as exc_port:
        load_config({"DATABASE_URL": "postgresql://secret_user:top_secret_pw@db.example:badport/neondb"})
    assert "top_secret_pw" not in str(exc_port.value)

    # HTTPS prod with -pooler. requires DATABASE_URL_DIRECT
    prod_base = {
        "SCHEDULING_PUBLIC_ORIGIN": "https://schedule.clinic.tw",
        "SCHEDULING_SESSION_SECRET": "a-very-strong-session-secret-0123456789",
        "SCHEDULING_SUPPORT_EMAIL": "ops@clinic.tw",
        "GOOGLE_CLIENT_ID": "cid",
        "GOOGLE_CLIENT_SECRET": "csecret",
        "GOOGLE_REDIRECT_URI": "https://schedule.clinic.tw/api/auth/google/callback",
        "DATABASE_URL": "postgresql://u:p@ep-cool-pooler.ap-southeast-1.aws.neon.tech/neondb",
    }
    with pytest.raises(ValueError, match="DATABASE_URL_DIRECT"):
        load_config(prod_base)

    # With DATABASE_URL_DIRECT set, HTTPS prod config validates cleanly
    ok_cfg = load_config(
        {
            **prod_base,
            "DATABASE_URL_DIRECT": "postgresql://u:p@ep-cool.ap-southeast-1.aws.neon.tech/neondb",
        }
    )
    assert ok_cfg.database_url_direct is not None


def test_init_sentry_warns_when_sdk_missing(caplog, monkeypatch):
    import builtins
    from scheduling.ops import init_sentry_if_configured

    orig_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "sentry_sdk":
            raise ImportError("No module named 'sentry_sdk'")
        return orig_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with caplog.at_level(logging.WARNING):
        assert init_sentry_if_configured("https://public@example.invalid/1") is False
    assert any("sentry-sdk" in rec.message for rec in caplog.records)


def test_readyz_deep_fail_closed_in_https_without_token(tmp_path):
    # Case 1: HTTPS public_origin without SCHEDULING_READYZ_DEEP_TOKEN
    cfg_https = load_config(
        {
            "SCHEDULING_PUBLIC_ORIGIN": "https://schedule.clinic.tw",
            "SCHEDULING_SESSION_SECRET": "a-very-strong-session-secret-0123456789",
            "SCHEDULING_SUPPORT_EMAIL": "ops@clinic.tw",
            "GOOGLE_CLIENT_ID": "cid",
            "GOOGLE_CLIENT_SECRET": "csecret",
            "GOOGLE_REDIRECT_URI": "https://schedule.clinic.tw/api/auth/google/callback",
        }
    )
    app_https = create_app(tmp_path / "https_deep.sqlite3", start_executor=False, config=cfg_https)
    with TestClient(app_https) as client:
        r = client.get("/readyz?deep=1")
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "READYZ_FORBIDDEN"
        assert r.headers.get("cache-control") == "no-store"

    # Case 2: Request scheme itself is https without token (even with localhost config)
    app_local = create_app(tmp_path / "local_scheme_https.sqlite3", start_executor=False)
    with TestClient(app_local, base_url="https://testserver") as client_s:
        r_s = client_s.get("/readyz?deep=1")
        assert r_s.status_code == 403
        assert r_s.json()["error"]["code"] == "READYZ_FORBIDDEN"


def test_nul_character_rejection_and_utc_iso_normalization(tmp_path):
    from scheduling.storage_common import encoded as storage_encoded
    from scheduling.storage_shared import format_iso_utc

    with pytest.raises(ValueError, match="NUL"):
        storage_encoded({"name": "bad\x00name"})
    # Literal escaped backslash + u0000 text (not a real NUL char) stays allowed
    assert storage_encoded({"note": "\\\\u0000"}) == '{"note":"\\\\\\\\u0000"}'

    # API rejects NUL characters cleanly with 422
    app = create_app(tmp_path / "nul_api.sqlite3", start_executor=False)
    cfg_raw = _make_schedule_month_config(month="2029-08", staff1_name="正常\x00名字", mon_a_target=2)
    with TestClient(app) as client:
        resp = client.post(
            "/api/guest/runs",
            headers={"Idempotency-Key": "nul-test"},
            json={"configuration": cfg_raw},
        )
        assert resp.status_code == 422

    # format_iso_utc normalizes Z and non-UTC offsets to +00:00
    assert format_iso_utc("2026-12-25T10:00:00Z") == "2026-12-25T10:00:00+00:00"
    assert format_iso_utc("2026-12-25T18:00:00+08:00") == "2026-12-25T10:00:00+00:00"


def test_lazy_api_app_export_does_not_eagerly_create_app(monkeypatch):
    import sys

    called = False
    import scheduling.api as api_mod

    orig_create = api_mod.create_app

    def spy_create(*args, **kwargs):
        nonlocal called
        called = True
        return orig_create(*args, **kwargs)

    # Importing scheduling.api must not invoke create_app at module load time
    monkeypatch.setattr(api_mod, "create_app", spy_create)
    assert "app" not in api_mod.__dict__
    assert called is False
    # Accessing __getattr__('app') creates it lazily on demand
    lazy_app = api_mod.__getattr__("app")
    assert called is True
    assert lazy_app.title
    assert sys.modules["scheduling.api"] is api_mod

