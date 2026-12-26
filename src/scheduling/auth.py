"""Google OAuth 2.0 (Authorization Code + PKCE) and server-side session management."""

from __future__ import annotations

import base64
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from .config import parse_session_ttl_seconds
from .repository import Repository

logger = logging.getLogger(__name__)

SESSION_COOKIE_NAME = "scheduling_session"
OAUTH_TXN_COOKIE_NAME = "scheduling_oauth_txn"
OAUTH_TXN_COOKIE_PATH = "/api/auth/google"
OAUTH_STATE_TTL_SECONDS = 600
DEFAULT_SESSION_TTL_SECONDS = 60 * 60 * 24 * 14
_MAX_CONSUMED_STATES = 2048
_MAX_OAUTH_TXN_LEN = 2048
_OAUTH_TXN_RE = re.compile(r"^[A-Za-z0-9_-]+$")

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"


class OAuthError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class GoogleUserInfo:
    sub: str
    email: str
    name: str | None = None
    picture_url: str | None = None


class GoogleOAuthClient(Protocol):
    def is_configured(self) -> bool: ...

    def build_authorization_url(self, *, state: str, code_challenge: str, redirect_uri: str) -> str: ...

    def exchange_code(self, *, code: str, code_verifier: str, redirect_uri: str) -> GoogleUserInfo: ...


def compute_pkce_challenge(code_verifier: str) -> str:
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def hash_session_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def sanitize_return_to(raw: str | None) -> str:
    if not raw or not isinstance(raw, str):
        return "/settings"
    candidate = raw.strip()
    if not candidate.startswith("/") or candidate.startswith("//") or "\\" in candidate:
        return "/settings"
    return candidate


class HttpGoogleOAuthClient:
    """Production Google OAuth 2.0 client using environment configuration and stdlib HTTP."""

    def __init__(
        self,
        *,
        client_id: str | None = None,
        client_secret: str | None = None,
        redirect_uri: str | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.client_id = (client_id if client_id is not None else os.environ.get("GOOGLE_CLIENT_ID", "")).strip()
        self.client_secret = (
            client_secret if client_secret is not None else os.environ.get("GOOGLE_CLIENT_SECRET", "")
        ).strip()
        self.configured_redirect_uri = (
            redirect_uri if redirect_uri is not None else os.environ.get("GOOGLE_REDIRECT_URI", "")
        ).strip()
        self.timeout = timeout

    def is_configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    def effective_redirect_uri(self, request_redirect_uri: str) -> str:
        return self.configured_redirect_uri or request_redirect_uri

    def build_authorization_url(self, *, state: str, code_challenge: str, redirect_uri: str) -> str:
        if not self.is_configured():
            raise OAuthError("OAUTH_NOT_CONFIGURED", "尚未設定 Google OAuth 憑證")
        params = {
            "client_id": self.client_id,
            "redirect_uri": self.effective_redirect_uri(redirect_uri),
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "access_type": "online",
            "prompt": "select_account",
        }
        return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"

    def exchange_code(self, *, code: str, code_verifier: str, redirect_uri: str) -> GoogleUserInfo:
        if not self.is_configured():
            raise OAuthError("OAUTH_NOT_CONFIGURED", "尚未設定 Google OAuth 憑證")
        token_payload = urlencode(
            {
                "code": code,
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "redirect_uri": self.effective_redirect_uri(redirect_uri),
                "grant_type": "authorization_code",
                "code_verifier": code_verifier,
            }
        ).encode("utf-8")
        token_req = Request(
            GOOGLE_TOKEN_URL,
            data=token_payload,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urlopen(token_req, timeout=self.timeout) as resp:
                token_data = json.loads(resp.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
            logger.warning("Google OAuth token exchange failed (%s)", type(exc).__name__)
            raise OAuthError("OAUTH_TOKEN_EXCHANGE_FAILED", "Google 授權碼交換失敗，請重新登入") from exc

        access_token = token_data.get("access_token")
        if not access_token:
            raise OAuthError("OAUTH_TOKEN_EXCHANGE_FAILED", "Google 未回傳有效存取權杖")

        userinfo_req = Request(
            GOOGLE_USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            method="GET",
        )
        try:
            with urlopen(userinfo_req, timeout=self.timeout) as resp:
                info = json.loads(resp.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
            logger.warning("Google OAuth userinfo fetch failed (%s)", type(exc).__name__)
            raise OAuthError("OAUTH_USERINFO_FAILED", "讀取 Google 帳號資訊失敗，請重新登入") from exc

        sub = str(info.get("sub") or "").strip()
        email = str(info.get("email") or "").strip()
        if not sub or not email:
            raise OAuthError("OAUTH_USERINFO_INVALID", "Google 帳號資訊缺少必要識別欄位")
        if info.get("email_verified") is not True:
            raise OAuthError("OAUTH_EMAIL_NOT_VERIFIED", "此 Google 帳號信箱尚未完成驗證，無法登入")
        name = str(info["name"]).strip() if info.get("name") else None
        picture = str(info["picture"]).strip() if info.get("picture") else None
        return GoogleUserInfo(sub=sub, email=email, name=name, picture_url=picture)


class FakeGoogleOAuthClient:
    """Offline deterministic OAuth 2.0 client for automated unit, API, and Playwright tests."""

    def __init__(
        self,
        users_by_code: dict[str, GoogleUserInfo] | None = None,
        *,
        default_code: str = "test-code-default",
        configured: bool = True,
    ) -> None:
        self.configured = configured
        self.default_code = default_code
        self.users_by_code: dict[str, GoogleUserInfo] = dict(
            users_by_code
            or {
                default_code: GoogleUserInfo(
                    sub="google-sub-default",
                    email="clinic.admin@example.com",
                    name="診所管理者",
                )
            }
        )
        self._issued: dict[str, tuple[str, str]] = {}
        self._lock = threading.Lock()

    def is_configured(self) -> bool:
        return self.configured

    def set_next_user(self, code: str, user: GoogleUserInfo) -> None:
        with self._lock:
            self.users_by_code[code] = user
            self.default_code = code

    def build_authorization_url(self, *, state: str, code_challenge: str, redirect_uri: str) -> str:
        if not self.configured:
            raise OAuthError("OAUTH_NOT_CONFIGURED", "尚未設定 Google OAuth 憑證")
        with self._lock:
            code = self.default_code
            self._issued[state] = (code_challenge, redirect_uri)
        return f"{redirect_uri}?{urlencode({'code': code, 'state': state})}"

    def exchange_code(self, *, code: str, code_verifier: str, redirect_uri: str) -> GoogleUserInfo:
        if not self.configured:
            raise OAuthError("OAUTH_NOT_CONFIGURED", "尚未設定 Google OAuth 憑證")
        with self._lock:
            user = self.users_by_code.get(code)
            matched = False
            expected_challenge = compute_pkce_challenge(code_verifier)
            for st, (challenge, redir) in list(self._issued.items()):
                if challenge == expected_challenge and redir == redirect_uri:
                    matched = True
                    del self._issued[st]
                    break
        if not matched:
            raise OAuthError("OAUTH_PKCE_MISMATCH", "PKCE 驗證失敗")
        if user is None:
            raise OAuthError("OAUTH_INVALID_CODE", "無效的 Google 授權碼")
        return user


def _derive_oauth_keys(secret: bytes) -> tuple[bytes, bytes]:
    enc_key = hmac.new(secret, b"scheduling-oauth-txn-enc-v1", hashlib.sha256).digest()
    mac_key = hmac.new(secret, b"scheduling-oauth-txn-mac-v1", hashlib.sha256).digest()
    return enc_key, mac_key


def _ctr_xor(data: bytes, key: bytes, nonce: bytes) -> bytes:
    out = bytearray(len(data))
    offset = 0
    counter = 0
    while offset < len(data):
        block = hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        chunk_len = min(len(block), len(data) - offset)
        for i in range(chunk_len):
            out[offset + i] = data[offset + i] ^ block[i]
        offset += chunk_len
        counter += 1
    return bytes(out)


def _seal_oauth_txn(payload: dict[str, Any], secret: bytes) -> str:
    enc_key, mac_key = _derive_oauth_keys(secret)
    plaintext = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    nonce = secrets.token_bytes(16)
    ciphertext = _ctr_xor(plaintext, enc_key, nonce)
    body = b"v1" + nonce + ciphertext
    tag = hmac.new(mac_key, body, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(body + tag).rstrip(b"=").decode("ascii")


def _open_oauth_txn(token: str, secret: bytes) -> dict[str, Any] | None:
    if not token or not isinstance(token, str) or len(token) > _MAX_OAUTH_TXN_LEN:
        return None
    if not _OAUTH_TXN_RE.match(token):
        return None
    try:
        padded = token + "=" * (-len(token) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        return None
    if base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii") != token:
        return None
    if len(raw) < 2 + 16 + 32 or not raw.startswith(b"v1"):
        return None
    body, tag = raw[:-32], raw[-32:]
    enc_key, mac_key = _derive_oauth_keys(secret)
    expected_tag = hmac.new(mac_key, body, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        return None
    nonce = body[2:18]
    ciphertext = body[18:]
    plaintext = _ctr_xor(ciphertext, enc_key, nonce)
    try:
        data = json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    if not all(isinstance(data.get(k), str) and data.get(k) for k in ("s", "v", "r", "t")):
        return None
    exp = data.get("e")
    if not isinstance(exp, (int, float)) or isinstance(exp, bool) or exp <= time.time():
        return None
    return data


class AuthService:
    """Manages Google OAuth PKCE/state lifecycle (stateless encrypted cookie) and DB-backed user sessions."""

    def __init__(
        self,
        repository: Repository,
        oauth_client: GoogleOAuthClient | None = None,
        *,
        state_ttl_seconds: int = OAUTH_STATE_TTL_SECONDS,
        session_ttl_seconds: int | None = None,
        session_secret: str | None = None,
    ) -> None:
        self.repository = repository
        self.oauth_client: GoogleOAuthClient = oauth_client or HttpGoogleOAuthClient()
        self.state_ttl_seconds = state_ttl_seconds
        if session_ttl_seconds is None:
            session_ttl_seconds = parse_session_ttl_seconds(os.environ.get("SESSION_TTL_SECONDS"))
        self.session_ttl_seconds = session_ttl_seconds
        raw_secret = (session_secret or os.environ.get("SCHEDULING_SESSION_SECRET") or "").strip()
        self._secret_bytes = (raw_secret or secrets.token_urlsafe(32)).encode("utf-8")
        # Bounded replay guard only records consumed states on callback completion (never on login start).
        self._consumed_states: OrderedDict[str, float] = OrderedDict()
        self._lock = threading.Lock()

    def is_oauth_configured(self) -> bool:
        return self.oauth_client.is_configured()

    def begin_login(self, *, redirect_uri: str, return_to: str | None = None) -> tuple[str, str, str]:
        if not self.is_oauth_configured():
            raise OAuthError("OAUTH_NOT_CONFIGURED", "尚未設定 Google OAuth 憑證")
        safe_return_to = sanitize_return_to(return_to)
        state = secrets.token_urlsafe(32)
        code_verifier = secrets.token_urlsafe(64)
        code_challenge = compute_pkce_challenge(code_verifier)
        auth_url = self.oauth_client.build_authorization_url(
            state=state,
            code_challenge=code_challenge,
            redirect_uri=redirect_uri,
        )
        txn_cookie = _seal_oauth_txn(
            {
                "s": state,
                "v": code_verifier,
                "r": redirect_uri,
                "t": safe_return_to,
                "e": int(time.time()) + self.state_ttl_seconds,
            },
            self._secret_bytes,
        )
        return auth_url, state, txn_cookie

    def complete_login(
        self,
        *,
        state: str | None,
        code: str | None,
        txn_cookie: str | None,
        revoke_token: str | None = None,
    ) -> tuple[dict[str, Any], str, str]:
        if not state or not code:
            raise OAuthError("OAUTH_INVALID_CALLBACK", "缺少必要的 OAuth 參數")
        payload = _open_oauth_txn(txn_cookie or "", self._secret_bytes)
        if payload is None or not hmac.compare_digest(payload["s"], state):
            raise OAuthError("INVALID_OAUTH_STATE", "登入驗證狀態無效或已過期，請重新登入")

        now_ts = time.time()
        with self._lock:
            expired = [k for k, exp in self._consumed_states.items() if exp <= now_ts]
            for k in expired:
                del self._consumed_states[k]
            if state in self._consumed_states:
                raise OAuthError("INVALID_OAUTH_STATE", "登入驗證狀態已使用，請重新登入")
            self._consumed_states[state] = float(payload["e"])
            while len(self._consumed_states) > _MAX_CONSUMED_STATES:
                self._consumed_states.popitem(last=False)

        user_info = self.oauth_client.exchange_code(
            code=code,
            code_verifier=payload["v"],
            redirect_uri=payload["r"],
        )
        user, raw_token = self._upsert_user_and_create_session(user_info, revoke_token=revoke_token)
        return user, raw_token, sanitize_return_to(payload["t"])

    def _upsert_user_and_create_session(
        self, info: GoogleUserInfo, *, revoke_token: str | None = None
    ) -> tuple[dict[str, Any], str]:
        now_dt = datetime.now(UTC)
        now = now_dt.isoformat()
        expires_at = (now_dt + timedelta(seconds=self.session_ttl_seconds)).isoformat()
        raw_token = secrets.token_urlsafe(32)
        token_hash = hash_session_token(raw_token)
        session_id = str(uuid4())

        with self.repository.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if revoke_token and isinstance(revoke_token, str):
                old_hash = hash_session_token(revoke_token)
                db.execute(
                    "UPDATE auth_sessions SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL",
                    (now, old_hash),
                )
            existing = db.execute(
                "SELECT id, workspace_id FROM users WHERE google_sub=?",
                (info.sub,),
            ).fetchone()
            if existing is None:
                user_id = str(uuid4())
                workspace_id = str(uuid4())
                db.execute(
                    "INSERT INTO workspaces(id, kind, created_at) VALUES (?, 'ACCOUNT', ?)",
                    (workspace_id, now),
                )
                db.execute(
                    """INSERT INTO users(id, google_sub, email, name, picture_url, workspace_id, created_at, updated_at)
                    VALUES (?,?,?,?,?,?,?,?)""",
                    (user_id, info.sub, info.email, info.name, info.picture_url, workspace_id, now, now),
                )
            else:
                user_id = existing["id"]
                workspace_id = existing["workspace_id"]
                db.execute(
                    "UPDATE users SET email=?, name=?, picture_url=?, updated_at=? WHERE id=?",
                    (info.email, info.name, info.picture_url, now, user_id),
                )

            db.execute(
                """INSERT INTO auth_sessions(id, token_hash, user_id, workspace_id, created_at, expires_at, revoked_at)
                VALUES (?,?,?,?,?,?,NULL)""",
                (session_id, token_hash, user_id, workspace_id, now, expires_at),
            )

        return (
            {
                "sessionId": session_id,
                "userId": user_id,
                "workspaceId": workspace_id,
                "email": info.email,
                "name": info.name,
                "pictureUrl": info.picture_url,
            },
            raw_token,
        )

    def resolve_session(self, raw_token: str | None) -> dict[str, Any] | None:
        if not raw_token or not isinstance(raw_token, str):
            return None
        token_hash = hash_session_token(raw_token)
        now = datetime.now(UTC).isoformat()
        with self.repository.connect() as db:
            row = db.execute(
                """SELECT s.id AS session_id, s.user_id, s.workspace_id, s.expires_at,
                          u.email, u.name, u.picture_url
                FROM auth_sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ? AND s.revoked_at IS NULL AND s.expires_at > ?""",
                (token_hash, now),
            ).fetchone()
        if row is None:
            return None
        return {
            "sessionId": row["session_id"],
            "userId": row["user_id"],
            "workspaceId": row["workspace_id"],
            "email": row["email"],
            "name": row["name"],
            "pictureUrl": row["picture_url"],
        }

    def revoke_session(self, raw_token: str | None) -> bool:
        if not raw_token or not isinstance(raw_token, str):
            return False
        token_hash = hash_session_token(raw_token)
        now = datetime.now(UTC).isoformat()
        with self.repository.connect() as db:
            cursor = db.execute(
                "UPDATE auth_sessions SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL",
                (now, token_hash),
            )
            return cursor.rowcount > 0
