#!/bin/bash
# Runs once, on an EMPTY data volume (official postgres image behaviour).
# Changing this file later has no effect on an existing volume: use `make reset`.
set -euo pipefail

# Prod-like mode passes the role passwords as files (POSTGRES_*_PASSWORD_FILE), the way the
# image itself reads POSTGRES_PASSWORD_FILE.
for name in POSTGRES_MIGRATOR_PASSWORD POSTGRES_APP_PASSWORD POSTGRES_READONLY_PASSWORD; do
  file_var="${name}_FILE"
  if [ -n "${!file_var:-}" ]; then
    export "$name=$(cat "${!file_var}")"
  fi
done

psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v db="$POSTGRES_DB" \
  -v migrator_pw="$POSTGRES_MIGRATOR_PASSWORD" \
  -v app_pw="$POSTGRES_APP_PASSWORD" \
  -v ro_pw="$POSTGRES_READONLY_PASSWORD" <<'SQL'
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE ROLE app_migrator LOGIN PASSWORD :'migrator_pw';
CREATE ROLE app_rw LOGIN PASSWORD :'app_pw';
CREATE ROLE readonly LOGIN PASSWORD :'ro_pw';

GRANT CONNECT ON DATABASE :"db" TO app_migrator, app_rw, readonly;

ALTER SCHEMA public OWNER TO app_migrator;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA langgraph AUTHORIZATION app_migrator;

GRANT USAGE ON SCHEMA public, langgraph TO app_rw;
GRANT USAGE ON SCHEMA public TO readonly;

ALTER DEFAULT PRIVILEGES FOR ROLE app_migrator IN SCHEMA public, langgraph
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app_rw;
ALTER DEFAULT PRIVILEGES FOR ROLE app_migrator IN SCHEMA public, langgraph
  GRANT USAGE, SELECT ON SEQUENCES TO app_rw;
ALTER DEFAULT PRIVILEGES FOR ROLE app_migrator IN SCHEMA public
  GRANT SELECT ON TABLES TO readonly;
SQL
