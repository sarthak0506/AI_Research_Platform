#!/usr/bin/env bash
# Back up a running ResearchOS stack: a pg_dump of the application database (custom format) and
# a Valkey RDB snapshot, into ./backups/<UTC time>/ (git-ignored, mode 700).
#
#   scripts/backup.sh [compose-project]     (default: researchos; researchos-prod for prod-like)
#
# Passwords never leave the containers: each command reads its own environment or secret file.
# Restore: docs/runbooks/restore-backup.md
set -euo pipefail

project="${1:-researchos}"
repo="$(cd "$(dirname "$0")/.." && pwd)"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
dir="$repo/backups/$stamp"

for service in postgres valkey; do
  if [ -z "$(docker ps -q --filter "name=^${project}-${service}-1$")" ]; then
    echo "${project}-${service}-1 is not running (start the stack first)" >&2
    exit 1
  fi
done

umask 077
mkdir -p "$dir"

docker exec "${project}-postgres-1" sh -c \
  'pg_dump --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --format=custom' \
  > "$dir/postgres.dump"

# The password is an environment variable in dev and a secret file in prod-like mode.
docker exec "${project}-valkey-1" sh -c \
  'pw="$(cat /run/secrets/VALKEY_PASSWORD 2>/dev/null || printf %s "$VALKEY_PASSWORD")";
   REDISCLI_AUTH="$pw" valkey-cli --rdb - 2>/dev/null' \
  > "$dir/valkey.rdb"

test -s "$dir/postgres.dump" || { echo "postgres dump is empty" >&2; exit 1; }
test -s "$dir/valkey.rdb" || { echo "valkey snapshot is empty" >&2; exit 1; }
( cd "$dir" && sha256sum postgres.dump valkey.rdb > SHA256SUMS )
echo "backup written to backups/$stamp ($(du -sh "$dir" | cut -f1))"
