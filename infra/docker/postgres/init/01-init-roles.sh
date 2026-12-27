#!/usr/bin/env bash
set -euo pipefail

# Runs once on fresh Postgres volume initialization.
# Creates:
#   1. Required extensions (`vector`, `pgcrypto`)
#   2. `rag_admin` — schema owner role used by migrations (NOT a superuser)
#   3. `rag_app`   — runtime role used by API & workers (NOSUPERUSER, NOBYPASSRLS)
#
# Why this matters: PostgreSQL SUPERUSER roles bypass even `FORCE ROW LEVEL SECURITY`.
# Running application queries as `rag_app` makes tenant RLS policies truly enforceable.

psql -v ON_ERROR_STOP=1 \
     -v rag_admin_user="$RAG_ADMIN_USER" \
     -v rag_admin_password="$RAG_ADMIN_PASSWORD" \
     -v rag_app_user="$RAG_APP_USER" \
     -v rag_app_password="$RAG_APP_PASSWORD" \
     --username "$POSTGRES_USER" \
     --dbname "$POSTGRES_DB" <<'EOSQL'
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

SELECT format(
    'CREATE ROLE %I WITH LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS',
    :'rag_admin_user',
    :'rag_admin_password'
)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'rag_admin_user')\gexec

SELECT format(
    'CREATE ROLE %I WITH LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS',
    :'rag_app_user',
    :'rag_app_password'
)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'rag_app_user')\gexec

-- Allow rag_admin to own and create objects in `public` for migrations.
SELECT format('GRANT ALL ON SCHEMA public TO %I', :'rag_admin_user')\gexec

-- Give rag_app read access to future tables. Each migration must explicitly grant
-- only the DML operations required by the application.
SELECT format('GRANT USAGE ON SCHEMA public TO %I', :'rag_app_user')\gexec
SELECT format(
    'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT SELECT ON TABLES TO %I',
    :'rag_admin_user',
    :'rag_app_user'
)\gexec
SELECT format(
    'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO %I',
    :'rag_admin_user',
    :'rag_app_user'
)\gexec
EOSQL
