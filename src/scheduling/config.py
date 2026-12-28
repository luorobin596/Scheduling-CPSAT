"""Centralized environment configuration for the scheduling web service."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import ipaddress
import os
from pathlib import Path
import secrets
from urllib.parse import urlparse, urlsplit

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SESSION_TTL_SECONDS = 60 * 60 * 24 * 14
MIN_SESSION_TTL_SECONDS = 60
MAX_SESSION_TTL_SECONDS = 60 * 60 * 24 * 90
DEFAULT_SUPPORT_EMAIL = "support@clinic-scheduling.example"

IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


def _validate_postgres_url(name: str, raw: str | None) -> str | None:
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() not in ("postgres", "postgresql"):
        raise ValueError(f"{name} must use postgres:// or postgresql:// scheme")
    host = parsed.hostname
    if not host or any(ch.isspace() for ch in host):
        raise ValueError(f"{name} must include a valid hostname")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ValueError(f"{name} contains an invalid port") from exc
    return cleaned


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


def _format_normalized_origin(parsed) -> str | None:
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        return None
    if "@" in parsed.netloc or parsed.username is not None or parsed.password is not None:
        return None
    host = parsed.hostname.lower()
    if any(ch.isspace() for ch in host):
        return None
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    try:
        port = parsed.port
    except ValueError:
        return None
    if port is None or (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


def normalize_origin(raw: str | None, *, allow_trailing_slash: bool = False) -> str | None:
    """Strictly normalize an HTTP(S) origin; rejects userinfo, paths, queries, and fragments."""
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned or cleaned.lower() == "null":
        return None
    parsed = urlparse(cleaned)
    if parsed.params or parsed.query or parsed.fragment:
        return None
    if allow_trailing_slash:
        if parsed.path not in ("", "/"):
            return None
    elif parsed.path:
        return None
    return _format_normalized_origin(parsed)


def extract_origin_from_url(raw: str | None) -> str | None:
    """Extract normalized HTTP(S) origin from a full URL (e.g. Referer or redirect URI); rejects userinfo."""
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned or cleaned.lower() == "null":
        return None
    parsed = urlparse(cleaned)
    return _format_normalized_origin(parsed)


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
            net = ipaddress.ip_network(entry, strict=False)
        except ValueError as exc:
            raise ValueError(f"Invalid CIDR entry in SCHEDULING_TRUSTED_PROXIES: {entry!r}") from exc
        if net.prefixlen == 0:
            raise ValueError(f"SCHEDULING_TRUSTED_PROXIES must not contain /0 catch-all network: {entry!r}")
        networks.append(net)
    return tuple(networks)


def _parse_allowed_origins(raw: str | None) -> tuple[str, ...]:
    if not raw or not raw.strip():
        return ()
    origins: list[str] = []
    for part in raw.split(","):
        entry = part.strip()
        if not entry:
            continue
        normalized = normalize_origin(entry, allow_trailing_slash=True)
        if normalized is None:
            raise ValueError(f"Invalid origin entry in SCHEDULING_ALLOWED_ORIGINS: {entry!r}")
        if normalized not in origins:
            origins.append(normalized)
    return tuple(origins)


def parse_session_ttl_seconds(raw: str | None) -> int:
    cleaned = (raw or "").strip()
    if not cleaned:
        return DEFAULT_SESSION_TTL_SECONDS
    if not (cleaned.isascii() and cleaned.isdigit()):
        raise ValueError(f"Invalid SESSION_TTL_SECONDS: {raw!r}")
    value = int(cleaned)
    if value < MIN_SESSION_TTL_SECONDS or value > MAX_SESSION_TTL_SECONDS:
        raise ValueError(
            f"SESSION_TTL_SECONDS must be between {MIN_SESSION_TTL_SECONDS} and {MAX_SESSION_TTL_SECONDS}"
        )
    return value


def _parse_positive_int(name: str, raw: str | None, default: int) -> int:
    cleaned = (raw or "").strip()
    if not cleaned:
        return default
    try:
        value = int(cleaned)
    except ValueError as exc:
        raise ValueError(f"{name} must be a positive integer (got {raw!r})") from exc
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer (got {raw!r})")
    return value


def _parse_positive_float(name: str, raw: str | None, default: float) -> float:
    cleaned = (raw or "").strip()
    if not cleaned:
        return default
    try:
        value = float(cleaned)
    except ValueError as exc:
        raise ValueError(f"{name} must be a positive number (got {raw!r})") from exc
    if value <= 0 or value != value:
        raise ValueError(f"{name} must be a positive number (got {raw!r})")
    return value


def _resolve_web_dist_dir(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    candidates = (ROOT / "web" / "dist", Path.cwd() / "web" / "dist")
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate
    return candidates[0]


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
    support_email: str = DEFAULT_SUPPORT_EMAIL
    readyz_deep_token: str | None = None
    database_url: str | None = None
    database_url_direct: str | None = None
    web_dist_dir: Path = ROOT / "web" / "dist"
    guest_scheduling_enabled: bool = True
    guest_queue_heartbeat_seconds: float = 30.0
    guest_queue_max_wait_seconds: float = 300.0
    max_body_bytes: int = 524_288
    max_auth_budget_ms: int = 90_000
    max_guest_budget_ms: int = 60_000
    max_auth_queue: int = 50
    max_guest_queue: int = 20
    ratelimit_max_keys: int = 10_000
    rl_auth_run_per_min: int = 3
    rl_auth_run_per_hour: int = 30
    rl_guest_run_per_10min: int = 3
    rl_guest_run_per_hour: int = 10
    rl_oauth_per_min: int = 10
    rl_write_per_min: int = 60
    rl_read_auth_per_min: int = 180
    rl_read_guest_per_min: int = 300
    executor_mode: str = 'inline'
    role: str = 'web'
    cloud_run_project: str = ''
    cloud_run_region: str = 'asia-east1'
    cloud_run_solver_job: str = 'clinic-solver'
    cloud_run_max_concurrent_jobs: int = 2
    job_soft_budget_sec: int = 180
    run_lease_grace_sec: int = 60
    guest_worker_url: str = ''
    guest_sync_max_budget_ms: int = 45000
    max_runs_per_workspace_day: int = 10
    max_runs_per_workspace_month: int = 40
    global_max_auth_runs_per_day: int = 100
    global_max_guest_runs_per_day: int = 30
    turnstile_site_key: str = ''
    turnstile_secret_key: str = ''

    def __post_init__(self):
        if bool(self.turnstile_site_key.strip()) != bool(self.turnstile_secret_key.strip()):
            raise ValueError("Configure both CLOUDFLARE_TURNSTILE_SITE_KEY and CLOUDFLARE_TURNSTILE_SECRET_KEY")


def load_config(environ: Mapping[str, str] | None = None) -> AppConfig:
    env = os.environ if environ is None else environ

    data_dir_raw = (env.get("SCHEDULING_DATA_DIR") or "").strip()
    data_dir = Path(data_dir_raw) if data_dir_raw else ROOT / "data"
    web_dist_dir = _resolve_web_dist_dir((env.get("SCHEDULING_WEB_DIST_DIR") or "").strip() or None)

    database_url = _validate_postgres_url("DATABASE_URL", env.get("DATABASE_URL"))
    database_url_direct = _validate_postgres_url("DATABASE_URL_DIRECT", env.get("DATABASE_URL_DIRECT"))

    # Prefer SCHEDULING_COOKIE_SECURE, fall back to legacy COOKIE_SECURE.
    cookie_secure = parse_bool_env(env.get("SCHEDULING_COOKIE_SECURE"))
    if cookie_secure is None:
        cookie_secure = parse_bool_env(env.get("COOKIE_SECURE"))

    public_origin_raw = (env.get("SCHEDULING_PUBLIC_ORIGIN") or "").strip()
    public_origin: str | None = None
    if public_origin_raw:
        public_origin = normalize_origin(public_origin_raw, allow_trailing_slash=True)
        if public_origin is None:
            raise ValueError(f"Invalid SCHEDULING_PUBLIC_ORIGIN: {public_origin_raw!r}")

    allowed_origins = _parse_allowed_origins(env.get("SCHEDULING_ALLOWED_ORIGINS"))
    trusted_proxies = _parse_trusted_proxies(env.get("SCHEDULING_TRUSTED_PROXIES"))
    trust_cf_header = bool(parse_bool_env(env.get("SCHEDULING_TRUST_CF_HEADER")))

    google_client_id = (env.get("GOOGLE_CLIENT_ID") or "").strip()
    google_client_secret = (env.get("GOOGLE_CLIENT_SECRET") or "").strip()
    google_redirect_uri = (env.get("GOOGLE_REDIRECT_URI") or "").strip()
    support_email = (env.get("SCHEDULING_SUPPORT_EMAIL") or "").strip() or DEFAULT_SUPPORT_EMAIL
    readyz_deep_token = (env.get("SCHEDULING_READYZ_DEEP_TOKEN") or "").strip() or None

    session_secret_raw = (env.get("SCHEDULING_SESSION_SECRET") or "").strip()
    is_https_prod = bool(public_origin and public_origin.startswith("https://"))
    if is_https_prod:
        if len(session_secret_raw) < 16:
            raise ValueError(
                "SCHEDULING_SESSION_SECRET must be set (>= 16 chars) when SCHEDULING_PUBLIC_ORIGIN uses https://"
            )
        if cookie_secure is False:
            raise ValueError(
                "COOKIE_SECURE / SCHEDULING_COOKIE_SECURE cannot be false when SCHEDULING_PUBLIC_ORIGIN uses https://"
            )
        if google_client_id and google_client_secret:
            redirect_origin = extract_origin_from_url(google_redirect_uri)
            if not google_redirect_uri or redirect_origin != public_origin:
                raise ValueError(
                    "GOOGLE_REDIRECT_URI must be set and match SCHEDULING_PUBLIC_ORIGIN when OAuth is enabled over https://"
                )
        if "@" not in support_email or support_email.lower().endswith(".example"):
            raise ValueError(
                "SCHEDULING_SUPPORT_EMAIL must be a valid non-.example address when SCHEDULING_PUBLIC_ORIGIN uses https://"
            )
        if database_url and "-pooler." in (urlsplit(database_url).hostname or "").lower() and not database_url_direct:
            raise ValueError(
                "DATABASE_URL_DIRECT must be set when SCHEDULING_PUBLIC_ORIGIN uses https:// and DATABASE_URL uses a Neon pooler endpoint (-pooler.)"
            )

    session_secret = session_secret_raw or secrets.token_urlsafe(32)
    session_ttl_seconds = parse_session_ttl_seconds(env.get("SESSION_TTL_SECONDS"))

    email_delivery_enabled = bool(parse_bool_env(env.get("SCHEDULING_EMAIL_DELIVERY_ENABLED")))
    sentry_dsn = (env.get("SENTRY_DSN") or "").strip() or None

    guest_sched_raw = parse_bool_env(env.get("GUEST_SCHEDULING_ENABLED"))
    guest_scheduling_enabled = True if guest_sched_raw is None else guest_sched_raw

    if env.get("SCHEDULING_EXECUTOR_MODE", "inline") not in ("inline", "cloud_run_job"):
        raise ValueError("Invalid SCHEDULING_EXECUTOR_MODE")
    if env.get("SCHEDULING_ROLE", "web") not in ("web", "solver_job", "guest_worker"):
        raise ValueError("Invalid SCHEDULING_ROLE")
    return AppConfig(
        executor_mode=env.get("SCHEDULING_EXECUTOR_MODE", "inline").strip(),
        role=env.get("SCHEDULING_ROLE", "web").strip(),
        cloud_run_project=env.get("SCHEDULING_CLOUD_RUN_PROJECT", "").strip(),
        cloud_run_region=env.get("SCHEDULING_CLOUD_RUN_REGION", "asia-east1").strip(),
        cloud_run_solver_job=env.get("SCHEDULING_CLOUD_RUN_SOLVER_JOB", "clinic-solver").strip(),
        cloud_run_max_concurrent_jobs=_parse_positive_int("SCHEDULING_CLOUD_RUN_MAX_CONCURRENT_JOBS", env.get("SCHEDULING_CLOUD_RUN_MAX_CONCURRENT_JOBS"), 2),
        job_soft_budget_sec=_parse_positive_int("SCHEDULING_JOB_SOFT_BUDGET_SEC", env.get("SCHEDULING_JOB_SOFT_BUDGET_SEC"), 180),
        run_lease_grace_sec=_parse_positive_int("SCHEDULING_RUN_LEASE_GRACE_SEC", env.get("SCHEDULING_RUN_LEASE_GRACE_SEC"), 60),
        guest_worker_url=env.get("SCHEDULING_GUEST_WORKER_URL", "").strip().rstrip("/"),
        guest_sync_max_budget_ms=_parse_positive_int("SCHEDULING_GUEST_SYNC_MAX_BUDGET_MS", env.get("SCHEDULING_GUEST_SYNC_MAX_BUDGET_MS"), 45000),
        max_runs_per_workspace_day=_parse_positive_int("SCHEDULING_MAX_RUNS_PER_WORKSPACE_DAY", env.get("SCHEDULING_MAX_RUNS_PER_WORKSPACE_DAY"), 10),
        max_runs_per_workspace_month=_parse_positive_int("SCHEDULING_MAX_RUNS_PER_WORKSPACE_MONTH", env.get("SCHEDULING_MAX_RUNS_PER_WORKSPACE_MONTH"), 40),
        global_max_auth_runs_per_day=_parse_positive_int("SCHEDULING_GLOBAL_MAX_AUTH_RUNS_PER_DAY", env.get("SCHEDULING_GLOBAL_MAX_AUTH_RUNS_PER_DAY"), 100),
        global_max_guest_runs_per_day=_parse_positive_int("SCHEDULING_GLOBAL_MAX_GUEST_RUNS_PER_DAY", env.get("SCHEDULING_GLOBAL_MAX_GUEST_RUNS_PER_DAY"), 30),
        turnstile_site_key=env.get("CLOUDFLARE_TURNSTILE_SITE_KEY", "").strip(),
        turnstile_secret_key=env.get("CLOUDFLARE_TURNSTILE_SECRET_KEY", "").strip(),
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
        google_client_id=google_client_id,
        google_client_secret=google_client_secret,
        google_redirect_uri=google_redirect_uri,
        support_email=support_email,
        readyz_deep_token=readyz_deep_token,
        database_url=database_url,
        database_url_direct=database_url_direct,
        web_dist_dir=web_dist_dir,
        guest_scheduling_enabled=guest_scheduling_enabled,
        guest_queue_heartbeat_seconds=_parse_positive_float(
            "SCHEDULING_GUEST_QUEUE_HEARTBEAT_SEC",
            env.get("SCHEDULING_GUEST_QUEUE_HEARTBEAT_SEC"),
            30.0,
        ),
        guest_queue_max_wait_seconds=_parse_positive_float(
            "SCHEDULING_GUEST_QUEUE_MAX_WAIT_SEC",
            env.get("SCHEDULING_GUEST_QUEUE_MAX_WAIT_SEC"),
            300.0,
        ),
        max_body_bytes=_parse_positive_int(
            "SCHEDULING_MAX_BODY_BYTES", env.get("SCHEDULING_MAX_BODY_BYTES"), 524_288
        ),
        max_auth_budget_ms=_parse_positive_int(
            "SCHEDULING_MAX_AUTH_BUDGET_MS", env.get("SCHEDULING_MAX_AUTH_BUDGET_MS"), 90_000
        ),
        max_guest_budget_ms=_parse_positive_int(
            "SCHEDULING_MAX_GUEST_BUDGET_MS", env.get("SCHEDULING_MAX_GUEST_BUDGET_MS"), 60_000
        ),
        max_auth_queue=_parse_positive_int(
            "SCHEDULING_MAX_AUTH_QUEUE", env.get("SCHEDULING_MAX_AUTH_QUEUE"), 50
        ),
        max_guest_queue=_parse_positive_int(
            "SCHEDULING_MAX_GUEST_QUEUE", env.get("SCHEDULING_MAX_GUEST_QUEUE"), 20
        ),
        ratelimit_max_keys=_parse_positive_int(
            "SCHEDULING_RATELIMIT_MAX_KEYS", env.get("SCHEDULING_RATELIMIT_MAX_KEYS"), 10_000
        ),
        rl_auth_run_per_min=_parse_positive_int(
            "SCHEDULING_RL_AUTH_RUN_PER_MIN", env.get("SCHEDULING_RL_AUTH_RUN_PER_MIN"), 3
        ),
        rl_auth_run_per_hour=_parse_positive_int(
            "SCHEDULING_RL_AUTH_RUN_PER_HOUR", env.get("SCHEDULING_RL_AUTH_RUN_PER_HOUR"), 30
        ),
        rl_guest_run_per_10min=_parse_positive_int(
            "SCHEDULING_RL_GUEST_RUN_PER_10MIN", env.get("SCHEDULING_RL_GUEST_RUN_PER_10MIN"), 3
        ),
        rl_guest_run_per_hour=_parse_positive_int(
            "SCHEDULING_RL_GUEST_RUN_PER_HOUR", env.get("SCHEDULING_RL_GUEST_RUN_PER_HOUR"), 10
        ),
        rl_oauth_per_min=_parse_positive_int(
            "SCHEDULING_RL_OAUTH_PER_MIN", env.get("SCHEDULING_RL_OAUTH_PER_MIN"), 10
        ),
        rl_write_per_min=_parse_positive_int(
            "SCHEDULING_RL_WRITE_PER_MIN", env.get("SCHEDULING_RL_WRITE_PER_MIN"), 60
        ),
        rl_read_auth_per_min=_parse_positive_int(
            "SCHEDULING_RL_READ_AUTH_PER_MIN", env.get("SCHEDULING_RL_READ_AUTH_PER_MIN"), 180
        ),
        rl_read_guest_per_min=_parse_positive_int(
            "SCHEDULING_RL_READ_GUEST_PER_MIN", env.get("SCHEDULING_RL_READ_GUEST_PER_MIN"), 300
        ),
    )
