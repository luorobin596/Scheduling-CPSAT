#!/usr/bin/env bash
# ==============================================================================
# Daily encrypted PostgreSQL backup -> Cloudflare R2 (30-day UTC retention)
# ==============================================================================
# IMPORTANT SECURITY WARNING:
#   Store the `age` private decryption key (or `gpg` symmetric passphrase)
#   OFFLINE in a password manager — NEVER store decryption keys on the VPS
#   inside .env.app or .env.backup!
#
# R2 COMPATIBILITY NOTE:
#   AWS CLI v2.23+ defaults to CRC checksums that can break Cloudflare R2 unless
#   AWS_DEFAULT_REGION=auto and checksum calculation/validation are set to
#   "when_required". Defaults are exported below.
#
# Requires DATABASE_URL_DIRECT (non-pooler endpoint!), R2 credentials, and
# EITHER BACKUP_AGE_RECIPIENT (recommended) OR BACKUP_GPG_PASSPHRASE.

set -euo pipefail
umask 077

export AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-auto}"
export AWS_REQUEST_CHECKSUM_CALCULATION="${AWS_REQUEST_CHECKSUM_CALCULATION:-when_required}"
export AWS_RESPONSE_CHECKSUM_VALIDATION="${AWS_RESPONSE_CHECKSUM_VALIDATION:-when_required}"

BACKUP_SUCCEEDED=0
WORKDIR=""
BACKUP_ALERT_WEBHOOK_URL="${BACKUP_ALERT_WEBHOOK_URL:-}"
BACKUP_HEARTBEAT_URL="${BACKUP_HEARTBEAT_URL:-}"

on_exit() {
  local exit_code="$?"
  if [[ -n "$WORKDIR" && -d "$WORKDIR" ]]; then
    rm -rf "$WORKDIR"
  fi
  if [[ "$exit_code" -ne 0 || "$BACKUP_SUCCEEDED" -ne 1 ]]; then
    if [[ -n "${BACKUP_ALERT_WEBHOOK_URL:-}" ]] && command -v curl >/dev/null 2>&1; then
      curl -fsS -m 10 -X POST -H "Content-Type: application/json" \
        -d "{\"text\":\"[clinic-scheduling] Daily PostgreSQL R2 backup FAILED (exit=${exit_code})\"}" \
        "$BACKUP_ALERT_WEBHOOK_URL" >/dev/null 2>&1 || true
    fi
  fi
  return "$exit_code"
}
trap on_exit EXIT

: "${DATABASE_URL_DIRECT:?DATABASE_URL_DIRECT must be set to the direct (non-pooler) PostgreSQL URL}"
: "${R2_ENDPOINT_URL:?R2_ENDPOINT_URL must be set (e.g. https://<account-id>.r2.cloudflarestorage.com)}"
: "${R2_BUCKET:?R2_BUCKET must be set}"

R2_PREFIX="${R2_PREFIX:-pg-daily}"
# Strip leading and trailing slashes cleanly
R2_PREFIX="${R2_PREFIX#/}"
R2_PREFIX="${R2_PREFIX%/}"
if [[ -z "$R2_PREFIX" ]]; then
  echo "ERROR: R2_PREFIX must not be empty or root '/'." >&2
  exit 2
fi

BACKUP_RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-30}"
if [[ ! "$BACKUP_RETENTION_DAYS" =~ ^[0-9]+$ ]] || (( 10#$BACKUP_RETENTION_DAYS < 7 )); then
  echo "ERROR: BACKUP_RETENTION_DAYS must be an integer >= 7 (got '${BACKUP_RETENTION_DAYS}')." >&2
  exit 2
fi
RETENTION_DAYS=$(( 10#$BACKUP_RETENTION_DAYS ))

BACKUP_AGE_RECIPIENT="${BACKUP_AGE_RECIPIENT:-}"
BACKUP_GPG_PASSPHRASE="${BACKUP_GPG_PASSPHRASE:-}"

if [[ -z "$BACKUP_AGE_RECIPIENT" && -z "$BACKUP_GPG_PASSPHRASE" ]]; then
  echo "ERROR: Set either BACKUP_AGE_RECIPIENT or BACKUP_GPG_PASSPHRASE so backups are encrypted before upload." >&2
  exit 2
fi

# Preflight required CLI tools
REQUIRED_CMDS=(pg_dump pg_restore aws python3 sha256sum)
if [[ -n "$BACKUP_AGE_RECIPIENT" ]]; then
  REQUIRED_CMDS+=(age)
else
  REQUIRED_CMDS+=(gpg)
fi
if [[ -n "$BACKUP_ALERT_WEBHOOK_URL" || -n "$BACKUP_HEARTBEAT_URL" ]]; then
  REQUIRED_CMDS+=(curl)
fi
for cmd in "${REQUIRED_CMDS[@]}"; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "ERROR: Required command '${cmd}' not found in PATH." >&2
    exit 2
  fi
done

WORKDIR="$(mktemp -d)"
PGPASS_FILE="${WORKDIR}/.pgpass"
PGENV_FILE="${WORKDIR}/pg_env.sh"

# Parse DATABASE_URL_DIRECT from environment via Python (NEVER put DSN/password in CLI argv / ps aux).
python3 - "$PGPASS_FILE" "$PGENV_FILE" <<'PY'
import os
import shlex
import sys
from urllib.parse import parse_qs, unquote, urlsplit

pgpass_path, pgenv_path = sys.argv[1], sys.argv[2]
raw_url = os.environ["DATABASE_URL_DIRECT"].strip()
parsed = urlsplit(raw_url)
if parsed.scheme.lower() not in ("postgres", "postgresql"):
    sys.stderr.write("ERROR: DATABASE_URL_DIRECT must use postgres:// or postgresql:// scheme.\n")
    sys.exit(2)
host = parsed.hostname or ""
if not host or any(ch.isspace() for ch in host):
    sys.stderr.write("ERROR: DATABASE_URL_DIRECT must include a valid hostname.\n")
    sys.exit(2)
if "-pooler." in host.lower():
    sys.stderr.write("ERROR: DATABASE_URL_DIRECT must point to a direct endpoint, NOT a -pooler. URL.\n")
    sys.exit(2)
try:
    port = str(parsed.port or 5432)
except ValueError:
    sys.stderr.write("ERROR: DATABASE_URL_DIRECT contains an invalid port.\n")
    sys.exit(2)
dbname = unquote((parsed.path or "").lstrip("/"))
if not dbname:
    sys.stderr.write("ERROR: DATABASE_URL_DIRECT must specify a database name.\n")
    sys.exit(2)
user = unquote(parsed.username or "")
password = unquote(parsed.password or "")

def escape_pgpass(value: str) -> str:
    return value.replace("\\", "\\\\").replace(":", "\\:")

if user or password:
    with open(pgpass_path, "w", encoding="utf-8") as f:
        f.write(
            f"{escape_pgpass(host)}:{escape_pgpass(port)}:{escape_pgpass(dbname)}:"
            f"{escape_pgpass(user)}:{escape_pgpass(password)}\n"
        )
    os.chmod(pgpass_path, 0o600)

qs = {k.lower(): v for k, v in parse_qs(parsed.query).items()}
env_map = {
    "PGHOST": host,
    "PGPORT": port,
    "PGDATABASE": dbname,
    "PGSSLMODE": (qs.get("sslmode", ["require"])[0] or "require"),
}
if user:
    env_map["PGUSER"] = user
if password:
    env_map["PGPASSFILE"] = pgpass_path
if "channel_binding" in qs and qs["channel_binding"]:
    env_map["PGCHANNELBINDING"] = qs["channel_binding"][0]
if "sslrootcert" in qs and qs["sslrootcert"]:
    env_map["PGSSLROOTCERT"] = qs["sslrootcert"][0]
if "options" in qs and qs["options"]:
    env_map["PGOPTIONS"] = " ".join(qs["options"])

with open(pgenv_path, "w", encoding="utf-8") as f:
    for key, val in env_map.items():
        f.write(f"export {key}={shlex.quote(val)}\n")
os.chmod(pgenv_path, 0o600)
PY

# shellcheck disable=SC1090
source "$PGENV_FILE"
rm -f "$PGENV_FILE"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
RAW_DUMP="${WORKDIR}/scheduling_${STAMP}.dump"

echo "[$(date -u +%FT%TZ)] Starting pg_dump (custom format, no credentials in argv)..."
pg_dump --format=custom --no-owner --no-acl --file="$RAW_DUMP"

if [[ ! -s "$RAW_DUMP" ]]; then
  echo "ERROR: pg_dump produced an empty archive." >&2
  exit 1
fi
pg_restore --list "$RAW_DUMP" >/dev/null

if [[ -n "$BACKUP_AGE_RECIPIENT" ]]; then
  ENC_FILE="${RAW_DUMP}.age"
  age -r "$BACKUP_AGE_RECIPIENT" -o "$ENC_FILE" "$RAW_DUMP"
else
  ENC_FILE="${RAW_DUMP}.gpg"
  printf '%s' "$BACKUP_GPG_PASSPHRASE" | gpg --batch --yes --pinentry-mode loopback --passphrase-fd 0 \
    --symmetric --cipher-algo AES256 --output "$ENC_FILE" "$RAW_DUMP"
fi
rm -f "$RAW_DUMP"

if [[ ! -s "$ENC_FILE" ]]; then
  echo "ERROR: Encrypted backup archive is empty." >&2
  exit 1
fi

BASENAME="$(basename "$ENC_FILE")"
SHA_FILE="${ENC_FILE}.sha256"
(
  cd "$WORKDIR"
  sha256sum "$BASENAME" > "${BASENAME}.sha256"
)

S3_URI="s3://${R2_BUCKET}/${R2_PREFIX}/${BASENAME}"
echo "[$(date -u +%FT%TZ)] Uploading encrypted dump to ${S3_URI}..."
aws s3 cp --endpoint-url "$R2_ENDPOINT_URL" "$ENC_FILE" "$S3_URI"
aws s3 cp --endpoint-url "$R2_ENDPOINT_URL" "$SHA_FILE" "${S3_URI}.sha256"

# Client-side retention pruning using true UTC LastModified from list-objects-v2,
# strict filename allowlist, and unconditional preservation of the latest 7 backup pairs.
echo "[$(date -u +%FT%TZ)] Pruning backups older than ${RETENTION_DAYS} days (keeping at least 7 latest)..."
LIST_JSON="${WORKDIR}/r2_list.json"
aws s3api list-objects-v2 \
  --endpoint-url "$R2_ENDPOINT_URL" \
  --bucket "$R2_BUCKET" \
  --prefix "${R2_PREFIX}/" \
  --output json > "$LIST_JSON"

KEYS_TO_DELETE="$(
  python3 - "$LIST_JSON" "$R2_PREFIX" "$RETENTION_DAYS" <<'PY'
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import re
import sys

list_path = Path(sys.argv[1])
prefix = sys.argv[2].strip("/") + "/"
retention_days = int(sys.argv[3])
cutoff = datetime.now(UTC) - timedelta(days=retention_days)
pattern = re.compile(r"^scheduling_.*\.dump\.(age|gpg)(\.sha256)?$")

raw = list_path.read_text(encoding="utf-8").strip()
payload = json.loads(raw) if raw else {}
contents = payload.get("Contents") or []

groups: dict[str, dict[str, object]] = {}
for obj in contents:
    key = str(obj.get("Key") or "")
    if not key.startswith(prefix):
        continue
    name = key[len(prefix):]
    if "/" in name or not pattern.match(name):
        continue
    lm_raw = str(obj.get("LastModified") or "")
    if not lm_raw:
        continue
    lm_dt = datetime.fromisoformat(lm_raw.replace("Z", "+00:00")).astimezone(UTC)
    base_name = name[:-7] if name.endswith(".sha256") else name
    grp = groups.setdefault(base_name, {"latest_ts": lm_dt, "keys": []})
    if lm_dt > grp["latest_ts"]:  # type: ignore[operator]
        grp["latest_ts"] = lm_dt
    grp["keys"].append(key)  # type: ignore[union-attr]

ordered = sorted(groups.items(), key=lambda item: item[1]["latest_ts"], reverse=True)  # type: ignore[arg-type,return-value]
for _base_name, grp in ordered[7:]:
    if grp["latest_ts"] < cutoff:  # type: ignore[operator]
        for key in grp["keys"]:  # type: ignore[union-attr]
            print(key)
PY
)"

if [[ -n "$KEYS_TO_DELETE" ]]; then
  while IFS= read -r obj_key; do
    [[ -z "$obj_key" ]] && continue
    echo "[$(date -u +%FT%TZ)] Deleting expired backup object: ${obj_key}"
    aws s3api delete-object \
      --endpoint-url "$R2_ENDPOINT_URL" \
      --bucket "$R2_BUCKET" \
      --key "$obj_key" >/dev/null
  done <<< "$KEYS_TO_DELETE"
fi

BACKUP_SUCCEEDED=1
if [[ -n "$BACKUP_HEARTBEAT_URL" ]]; then
  curl -fsS -m 10 "$BACKUP_HEARTBEAT_URL" >/dev/null 2>&1 || true
fi

echo "[$(date -u +%FT%TZ)] Backup completed successfully: ${S3_URI}"
