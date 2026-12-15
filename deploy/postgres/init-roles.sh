#!/usr/bin/env bash
# Database roles: fp_owner owns the tables and bypasses RLS (migrations, the panel,
# cross-tenant operation commands); fp_app is what web and worker use, with only
# SELECT/INSERT/UPDATE/DELETE and no DDL; fp_readonly is the panel's read-only SQL
# console, with only SELECT and no BYPASSRLS.
#
# This script only manages roles, passwords, per-role timeouts, CONNECT and schema USAGE.
# Table, sequence and function permissions are declared and applied only by
# `manage.py apply_grants` (autobot/db/grants.py): granting them here too would reopen,
# on every deploy, what grants.py restricts (audit_event, tenant_secret, ops_alert...).
# Run apply_grants after this script on a fresh database or a restore.
#
# Runs as the PostgreSQL superuser. The postgres image runs it on the first start of an
# empty volume (/docker-entrypoint-initdb.d); it is idempotent, so it can also be run by
# hand or in CI with PGHOST/PGPASSWORD set. POSTGRES_TEST_DB (local and CI only) creates
# the test database with the same setup; POSTGRES_TEST_DB_WORKERS=N (CI, pytest-xdist)
# also creates <test db>_gw0 .. _gw<N-1>, one per worker (fp_app cannot create databases).
# Unset or 0 creates nothing extra, which is the case of the production server. Needs psql 15+ (\getenv); the postgres:18 image
# and the ubuntu-24.04 CI runner have it.
set -euo pipefail

: "${FP_OWNER_PASSWORD:?FP_OWNER_PASSWORD is required}"
: "${FP_APP_PASSWORD:?FP_APP_PASSWORD is required}"
: "${FP_READONLY_PASSWORD:?FP_READONLY_PASSWORD is required}"
db="${POSTGRES_DB:-autobot}"

psql_su() {
  psql -v ON_ERROR_STOP=1 --no-psqlrc --quiet --username "${POSTGRES_USER:-postgres}" "$@"
}

# Passwords are read from the environment inside psql (\getenv), so they never appear in
# the process list. Do not enable log_statement for DDL: it would log them.
export FP_OWNER_PASSWORD FP_APP_PASSWORD FP_READONLY_PASSWORD
psql_su --dbname postgres <<'SQL'
\getenv owner_pw FP_OWNER_PASSWORD
\getenv app_pw FP_APP_PASSWORD
\getenv ro_pw FP_READONLY_PASSWORD
SELECT 'CREATE ROLE fp_owner' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'fp_owner')\gexec
SELECT 'CREATE ROLE fp_app' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'fp_app')\gexec
SELECT 'CREATE ROLE fp_readonly' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'fp_readonly')\gexec
ALTER ROLE fp_owner WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION BYPASSRLS
  PASSWORD :'owner_pw';
ALTER ROLE fp_app WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
  PASSWORD :'app_pw';
ALTER ROLE fp_readonly WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
  PASSWORD :'ro_pw';
-- Per-role timeouts (they apply to new sessions). fp_app has no idle_session_timeout:
-- Procrastinate keeps a LISTEN connection open and web connections are persistent.
-- fp_owner has no statement_timeout: migrations may be long.
ALTER ROLE fp_app SET lock_timeout = '10s';
ALTER ROLE fp_app SET statement_timeout = '60s';
ALTER ROLE fp_app SET idle_in_transaction_session_timeout = '60s';
ALTER ROLE fp_owner SET idle_in_transaction_session_timeout = '5min';
ALTER ROLE fp_readonly SET statement_timeout = '10s';
-- The SQL console cannot fill the disk: a sort or hash that spills to temporary files
-- is cancelled past 256 MB per session (within statement_timeout it could otherwise
-- write for 10 s at disk speed). Only a superuser can set it, so it lives here.
ALTER ROLE fp_readonly SET temp_file_limit = '256MB';
ALTER ROLE fp_readonly SET idle_in_transaction_session_timeout = '15s';
ALTER ROLE fp_readonly SET idle_session_timeout = '5min';
ALTER ROLE fp_readonly CONNECTION LIMIT 10;
-- The application roles only reach their own databases.
REVOKE CONNECT, TEMPORARY ON DATABASE postgres, template1 FROM PUBLIC;
SQL

names=("$db")
if [ -n "${POSTGRES_TEST_DB:-}" ]; then
  names+=("$POSTGRES_TEST_DB")
  for ((i = 0; i < ${POSTGRES_TEST_DB_WORKERS:-0}; i++)); do
    names+=("${POSTGRES_TEST_DB}_gw${i}")
  done
fi

for name in "${names[@]}"; do
  psql_su --dbname postgres -v name="$name" <<'SQL'
SELECT format('CREATE DATABASE %I OWNER fp_owner', :'name')
  WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'name')\gexec
SELECT format('ALTER DATABASE %I OWNER TO fp_owner', :'name')\gexec
-- No CONNECT or TEMP for everyone else; fp_app and fp_readonly only connect.
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', :'name')\gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO fp_app', :'name')\gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO fp_readonly', :'name')\gexec
SQL
  psql_su --dbname "$name" <<'SQL'
ALTER SCHEMA public OWNER TO fp_owner;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO fp_app;
GRANT USAGE ON SCHEMA public TO fp_readonly;
-- Older versions of this script left default privileges that handed fp_app every new
-- table; drop them (idempotent). Existing table grants are narrowed by apply_grants.
ALTER DEFAULT PRIVILEGES FOR ROLE fp_owner IN SCHEMA public
  REVOKE ALL ON TABLES FROM fp_app;
ALTER DEFAULT PRIVILEGES FOR ROLE fp_owner IN SCHEMA public
  REVOKE ALL ON SEQUENCES FROM fp_app;
SQL
done
