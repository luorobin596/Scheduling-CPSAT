from __future__ import annotations

from copy import deepcopy
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

import httpx
import pytest

from scheduling.api import create_app
from scheduling.auth import (
    AuthService,
    FakeGoogleOAuthClient,
    GoogleUserInfo,
    OAuthError,
    SESSION_COOKIE_NAME,
    sanitize_return_to,
)
from scheduling.contracts import split_configuration
from scheduling.repository import Repository


def test_auth_unit_pkce_state_single_use_and_session_revocation(tmp_path):
    repo = Repository(tmp_path / "auth_unit.sqlite3")
    fake = FakeGoogleOAuthClient(
        {
            "code-alice": GoogleUserInfo(sub="sub-alice", email="alice@clinic.tw", name="Alice"),
        },
        default_code="code-alice",
    )
    auth = AuthService(repo, oauth_client=fake)

    assert sanitize_return_to("/schedules?month=2027-01") == "/schedules?month=2027-01"
    assert sanitize_return_to("https://evil.example/phish") == "/settings"
    assert sanitize_return_to("//evil.example/phish") == "/settings"

    auth_url, state = auth.begin_login(redirect_uri="http://test/api/auth/google/callback", return_to="/settings")
    qs = parse_qs(urlparse(auth_url).query)
    assert qs["state"] == [state]
    assert qs["code"] == ["code-alice"]

    # Forged state is rejected
    with pytest.raises(OAuthError) as forged:
        auth.complete_login(state="forged-state", code="code-alice")
    assert forged.value.code == "INVALID_OAUTH_STATE"

    # Valid completion creates user + ACCOUNT workspace + session
    user1, token1, return_to = auth.complete_login(state=state, code="code-alice")
    assert return_to == "/settings"
    assert user1["email"] == "alice@clinic.tw"
    resolved = auth.resolve_session(token1)
    assert resolved is not None
    assert resolved["workspaceId"] == user1["workspaceId"]

    # State replay is rejected
    with pytest.raises(OAuthError) as replayed:
        auth.complete_login(state=state, code="code-alice")
    assert replayed.value.code == "INVALID_OAUTH_STATE"

    # Raw token is never stored plaintext in auth_sessions
    with repo.connect() as db:
        row = db.execute("SELECT token_hash FROM auth_sessions WHERE id=?", (user1["sessionId"],)).fetchone()
        assert row is not None
        assert row["token_hash"] != token1
        ws = db.execute("SELECT kind FROM workspaces WHERE id=?", (user1["workspaceId"],)).fetchone()
        assert ws["kind"] == "ACCOUNT"

    # Logout revokes session immediately
    assert auth.revoke_session(token1) is True
    assert auth.resolve_session(token1) is None

    # Re-login with same Google sub maps back to exact same workspace
    _, state2 = auth.begin_login(redirect_uri="http://test/api/auth/google/callback")
    user2, token2, _ = auth.complete_login(state=state2, code="code-alice")
    assert user2["workspaceId"] == user1["workspaceId"]
    assert user2["userId"] == user1["userId"]
    assert auth.resolve_session(token2) is not None


async def _login_client(client: httpx.AsyncClient, fake_oauth: FakeGoogleOAuthClient, code: str, user: GoogleUserInfo):
    fake_oauth.set_next_user(code, user)
    start = await client.get("/api/auth/google/login", follow_redirects=False)
    assert start.status_code == 302
    loc = start.headers["location"]
    cb = await client.get(loc, follow_redirects=False)
    assert cb.status_code == 302
    return cb


@pytest.mark.anyio
async def test_auth_api_login_logout_cookie_and_cross_account_isolation(tmp_path, artificial):
    fake_oauth = FakeGoogleOAuthClient()
    app = create_app(tmp_path / "auth_api.sqlite3", start_executor=False, oauth_client=fake_oauth)

    clinic_raw, _ = split_configuration(artificial)
    ft_ids = [s["staffId"] for s in clinic_raw["staff"] if s["employmentType"] == "FT"]

    transport = httpx.ASGITransport(app=app)
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://test") as client_a,
        httpx.AsyncClient(transport=transport, base_url="http://test") as client_b,
    ):
        # Unauthenticated /api/auth/me
        me0 = await client_a.get("/api/auth/me")
        assert me0.status_code == 200
        assert me0.json()["data"]["authenticated"] is False
        assert me0.json()["data"]["oauthConfigured"] is True

        # Unauthenticated access to protected endpoints returns 401
        assert (await client_a.get("/api/clinic-settings")).status_code == 401
        assert (await client_a.get("/api/monthly-leaves?month=2027-01")).status_code == 401

        # Login Account A
        cb_a = await _login_client(
            client_a,
            fake_oauth,
            "code-a",
            GoogleUserInfo(sub="sub-a", email="a@clinic.tw", name="診所甲"),
        )
        set_cookie = cb_a.headers.get("set-cookie", "")
        assert SESSION_COOKIE_NAME in set_cookie
        assert "httponly" in set_cookie.lower()
        assert "samesite=lax" in set_cookie.lower()

        me_a = await client_a.get("/api/auth/me")
        assert me_a.json()["data"]["authenticated"] is True
        assert me_a.json()["data"]["user"]["email"] == "a@clinic.tw"

        # Account A saves clinic settings, monthly leave, and creates a run
        save_c = await client_a.put("/api/clinic-settings", json={"clinicSettings": clinic_raw})
        assert save_c.status_code == 200
        saved_clinic_a = save_c.json()["data"]["clinicSettings"]
        save_l = await client_a.put(
            "/api/monthly-leaves",
            json={
                "monthlyLeave": {
                    "month": "2027-01",
                    "closedDates": ["2027-01-01"],
                    "requests": [{"staffId": sid, "submissionState": "SUBMITTED", "days": []} for sid in ft_ids],
                }
            },
        )
        assert save_l.status_code == 200
        run_a_resp = await client_a.post(
            "/api/runs",
            headers={"Idempotency-Key": "run-a-1"},
            json={"month": "2027-01"},
        )
        assert run_a_resp.status_code == 202
        run_a_id = run_a_resp.json()["data"]["runId"]

        # Login Account B
        await _login_client(
            client_b,
            fake_oauth,
            "code-b",
            GoogleUserInfo(sub="sub-b", email="b@clinic.tw", name="診所乙"),
        )
        me_b = await client_b.get("/api/auth/me")
        assert me_b.json()["data"]["user"]["workspaceId"] != me_a.json()["data"]["user"]["workspaceId"]

        # Account B cannot see Account A's clinic settings, leaves, or run (404 isolation)
        clinic_b = await client_b.get("/api/clinic-settings")
        assert clinic_b.status_code == 200
        assert clinic_b.json()["data"]["exists"] is False
        leave_b = await client_b.get("/api/monthly-leaves?month=2027-01")
        assert leave_b.status_code == 200
        assert leave_b.json()["data"]["exists"] is False
        assert (await client_b.get(f"/api/runs/{run_a_id}")).status_code == 404
        assert (await client_b.post(f"/api/runs/{run_a_id}/report")).status_code == 404
        runs_b = await client_b.get("/api/runs?month=2027-01")
        assert runs_b.json()["data"]["items"] == []

        # Account A logs out -> old cookie rejected immediately
        old_cookie = client_a.cookies.get(SESSION_COOKIE_NAME)
        logout_resp = await client_a.post("/api/auth/logout")
        assert logout_resp.status_code == 200
        assert (await client_a.get("/api/auth/me")).json()["data"]["authenticated"] is False
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
            cookies={SESSION_COOKIE_NAME: old_cookie},
        ) as stale_client:
            assert (await stale_client.get("/api/clinic-settings")).status_code == 401

        # Account A logs back in -> clinic settings & run restored
        await _login_client(
            client_a,
            fake_oauth,
            "code-a-2",
            GoogleUserInfo(sub="sub-a", email="a@clinic.tw", name="診所甲"),
        )
        clinic_a_again = await client_a.get("/api/clinic-settings")
        assert clinic_a_again.json()["data"]["exists"] is True
        assert clinic_a_again.json()["data"]["clinicSettings"]["staff"][0]["name"] == saved_clinic_a["staff"][0]["name"]
        assert (await client_a.get(f"/api/runs/{run_a_id}")).status_code == 200
        assert (await client_a.get(f"/api/deliveries/{uuid4()}")).status_code == 404
