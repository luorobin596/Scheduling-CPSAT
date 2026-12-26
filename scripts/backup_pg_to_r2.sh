#!/usr/bin/env bash
# Daily encrypted PostgreSQL backup (pg_dump custom format -> age/gpg encryption -> Cloudflare R2).
# Requires DATABASE_URL_DIRECT (never use pooled PgBouncer URL for pg_dump), R2 credentials,
# and EITHER BACKUP_AGE_RECIPIENT (recommended) OR BACKUP_GPG_PASSPHRASE.

set -euo pipefail
umask 077

: "${DATABASE_URL_DIRECT:?DATABASE_URL_DIRECT must be set to the direct PostgreSQL connection string}"
: "${R2_ENDPOINT_URL:?R2_ENDPOINT_URL must be set (e.g. https://<account-id>.r2.cloudflarestorage.com)}"
: "${R2_BUCKET:?R2_BUCKET must be set}"

R2_PREFIX="${R2_PREFIX:-pg-daily}"
BACKUP_RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-30}"
BACKUP_AGE_RECIPIENT="${BACKUP_AGE_RECIPIENT:-}"
BACKUP_GPG_PASSPHRASE="${BACKUP_GPG_PASSPHRASE:-}"
BACKUP_ALERT_WEBHOOK_URL="${BACKUP_ALERT_WEBHOOK_URL:-}"

if [[ -z "$BACKUP_AGE_RECIPIENT" && -z "$BACKUP_GPG_PASSPHRASE" ]]; then
  echo "ERROR: Set either BACKUP_AGE_RECIPIENT or BACKUP_GPG_PASSPHRASE so backups are encrypted before upload." >&2
  exit 2
fi

WORKDIR="$(mktemp -d)"
cleanup() {
  rm -rf "$WORKDIR"
}
notify_failure() {
  local exit_code="$?"
  if [[ -n "$BACKUP_ALERT_WEBHOOK_URL" ]]; then
    curl -fsS -m 10 -X POST -H "Content-Type: application/json" \
      -d "{\"text\":\"[clinic-scheduling] Daily PostgreSQL R2 backup FAILED (exit=${exit_code})\"}" \
      "$BACKUP_ALERT_WEBHOOK_URL" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT
trap notify_failure ERR

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
RAW_DUMP="${WORKDIR}/scheduling_${STAMP}.dump"

echo "[$(date -u +%FT%TZ)] Starting pg_dump (custom format)..."
pg_dump --format=custom --no-owner --no-acl --file="$RAW_DUMP" "$DATABASE_URL_DIRECT"

if [[ -n "$BACKUP_AGE_RECIPIENT" ]]; then
  ENC_FILE="${RAW_DUMP}.age"
  age -r "$BACKUP_AGE_RECIPIENT" -o "$ENC_FILE" "$RAW_DUMP"
else
  ENC_FILE="${RAW_DUMP}.gpg"
  printf '%s' "$BACKUP_GPG_PASSPHRASE" | gpg --batch --yes --passphrase-fd 0 \
    --symmetric --cipher-algo AES256 --output "$ENC_FILE" "$RAW_DUMP"
fi
rm -f "$RAW_DUMP"

BASENAME="$(basename "$ENC_FILE")"
SHA_FILE="${ENC_FILE}.sha256"
sha256sum "$ENC_FILE" > "$SHA_FILE"

S3_URI="s3://${R2_BUCKET}/${R2_PREFIX}/${BASENAME}"
echo "[$(date -u +%FT%TZ)] Uploading encrypted dump to ${S3_URI}..."
aws s3 cp --endpoint-url "$R2_ENDPOINT_URL" "$ENC_FILE" "$S3_URI"
aws s3 cp --endpoint-url "$R2_ENDPOINT_URL" "$SHA_FILE" "${S3_URI}.sha256"

# Client-side retention cleanup (complementing Cloudflare R2 bucket lifecycle rule of 30 days)
CUTOFF_EPOCH="$(date -u -d "-${BACKUP_RETENTION_DAYS} days" +%s)"
echo "[$(date -u +%FT%TZ)] Pruning backups older than ${BACKUP_RETENTION_DAYS} days..."
aws s3 ls --endpoint-url "$R2_ENDPOINT_URL" "s3://${R2_BUCKET}/${R2_PREFIX}/" | while read -r d t _size key; do
  [[ -z "${key:-}" ]] && continue
  file_epoch="$(date -u -d "${d} ${t}" +%s 2>/dev/null || echo 0)"
  if [[ "$file_epoch" -gt 0 && "$file_epoch" -lt "$CUTOFF_EPOCH" ]]; then
    aws s3 rm --endpoint-url "$R2_ENDPOINT_URL" "s3://${R2_BUCKET}/${R2_PREFIX}/${key}" >/dev/null
  fi
done

echo "[$(date -u +%FT%TZ)] Backup completed successfully: ${S3_URI}"
