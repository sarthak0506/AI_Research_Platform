#!/bin/sh
# One-shot (service langfuse-db-init): Langfuse's own role and database in the shared Postgres.
# Idempotent; re-running it resets the role's password to LANGFUSE_DB_PASSWORD. The password is
# passed as a psql variable and quoted with format(%L), never pasted into SQL text.
# (initdb/01-init.sh runs only on a fresh volume, so it is not used for this.)
set -eu
: "${LANGFUSE_DB_NAME:?}" "${LANGFUSE_DB_PASSWORD:?}"
psql -v ON_ERROR_STOP=1 -v pw="$LANGFUSE_DB_PASSWORD" -v db="$LANGFUSE_DB_NAME" <<'SQL'
SELECT format('CREATE ROLE langfuse LOGIN PASSWORD %L', :'pw')
  WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'langfuse') \gexec
SELECT format('ALTER ROLE langfuse PASSWORD %L', :'pw') \gexec
SELECT format('CREATE DATABASE %I OWNER langfuse', :'db')
  WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'db') \gexec
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', :'db') \gexec
SQL
echo "langfuse database ready"
