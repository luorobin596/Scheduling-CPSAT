"""Centralized environment configuration for the scheduling web service."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import ipaddress
import os
from pathlib import Path
import secrets
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SESSION_TTL_SECONDS = 60 * 60 * 24 * 14

IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


def parse_bool_env(raw: str | None) -> bool | None:
    if raw is None:
        return None
    cleaned = raw.strip().lower()
    if not cleaned:
        return None
    if cleaned in ("1", "true", "yes"):
        return True
    if cleaned in ("0", "false", "no"):
        return False
    raise ValueError(f"Invalid boolean environment value: {raw!r}")


def normalize_origin(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned or cleaned.lower() == "null":
        return None
    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        return None
    host = parsed.hostname.lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    try:
        port = parsed.port
    except ValueError:
        return None
    if port is None or (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


def _parse_trusted_proxies(raw: str | None) -> tuple[IPNetwork, ...]:
    if not raw or not raw.strip():
        return ()
    networks: list[IPNetwork] = []
    for part in raw.split(","):
        entry = part.strip()
        if not entry:
            continue
        if entry == "*":
            raise ValueError("SCHEDULING_TRUSTED_PROXIES must not contain wildcard '*'")
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError as exc:
            raise ValueError(f"Invalid CIDR entry in SCHEDULING_TRUSTED_PROXIES: {entry!r}") from exc
    return tuple(networks)


def _parse_allowed_origins(raw: str | None) -> tuple[str, ...]:
    if not raw or not raw.strip():
        return ()
    origins: list[str] = []
    for part in raw.split(","):
        entry = part.strip()
        if not entry:
            continue
        normalized = normalize_origin(entry)
        if normalized is None:
            raise ValueError(f"Invalid origin entry in SCHEDULING_ALLOWED_ORIGINS: {entry!r}")
        if normalized not in origins:
            origins.append(normalized)
    return tuple(origins)


@dataclass(frozen=True)
class AppConfig:
    data_dir: Path
    cookie_secure: bool | None
    public_origin: str | None
    allowed_origins: tuple[str, ...]
    trusted_proxies: tuple[IPNetwork, ...]
    trust_cf_header: bool
    session_secret: str
    session_ttl_seconds: int
    email_delivery_enabled: bool
    sentry_dsn: str | None
    google_client_id: str
    google_client_secret: str
    google_redirect_uri: str


def load_config(environ: Mapping[str, str] | None = None) -> AppConfig:
    env = os.environ if environ is None else environ

    data_dir_raw = (env.get("SCHEDULING_DATA_DIR") or "").strip()
    data_dir = Path(data_dir_raw) if data_dir_raw else ROOT / "data"

    # Prefer SCHEDULING_COOKIE_SECURE, fall back to legacy COOKIE_SECURE.
    cookie_secure = parse_bool_env(env.get("SCHEDULING_COOKIE_SECURE"))
    if cookie_secure is None:
        cookie_secure = parse_bool_env(env.get("COOKIE_SECURE"))

    public_origin_raw = (env.get("SCHEDULING_PUBLIC_ORIGIN") or "").strip()
    public_origin: str | None = None
    if public_origin_raw:
        public_origin = normalize_origin(public_origin_raw)
        if public_origin is None:
            raise ValueError(f"Invalid SCHEDULING_PUBLIC_ORIGIN: {public_origin_raw!r}")

    allowed_origins = _parse_allowed_origins(env.get("SCHEDULING_ALLOWED_ORIGINS"))
    trusted_proxies = _parse_trusted_proxies(env.get("SCHEDULING_TRUSTED_PROXIES"))
    trust_cf_header = bool(parse_bool_env(env.get("SCHEDULING_TRUST_CF_HEADER")))

    session_secret_raw = (env.get("SCHEDULING_SESSION_SECRET") or "").strip()
    if public_origin and public_origin.startswith("https://") and len(session_secret_raw) < 16:
        raise ValueError(
            "SCHEDULING_SESSION_SECRET must be set (>= 16 chars) when SCHEDULING_PUBLIC_ORIGIN uses https://"
        )
    session_secret = session_secret_raw or secrets.token_urlsafe(32)

    raw_ttl = (env.get("SESSION_TTL_SECONDS") or "").strip()
    session_ttl_seconds = (
        int(raw_ttl) if raw_ttl.isdigit() and int(raw_ttl) > 0 else DEFAULT_SESSION_TTL_SECONDS
    )

    email_delivery_enabled = bool(parse_bool_env(env.get("SCHEDULING_EMAIL_DELIVERY_ENABLED")))
    sentry_dsn = (env.get("SENTRY_DSN") or "").strip() or None

    return AppConfig(
        data_dir=data_dir,
        cookie_secure=cookie_secure,
        public_origin=public_origin,
        allowed_origins=allowed_origins,
        trusted_proxies=trusted_proxies,
        trust_cf_header=trust_cf_header,
        session_secret=session_secret,
        session_ttl_seconds=session_ttl_seconds,
        email_delivery_enabled=email_delivery_enabled,
        sentry_dsn=sentry_dsn,
        google_client_id=(env.get("GOOGLE_CLIENT_ID") or "").strip(),
        google_client_secret=(env.get("GOOGLE_CLIENT_SECRET") or "").strip(),
        google_redirect_uri=(env.get("GOOGLE_REDIRECT_URI") or "").strip(),
    )
