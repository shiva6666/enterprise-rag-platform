#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

# Containers pass variables directly, so .env is optional.
if [[ -f .env ]]; then
    set -a
    source .env
    set +a
fi

psql "$DATABASE_URL_ADMIN" -v ON_ERROR_STOP=1 -c \
    "CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"

for migration in migrations/[0-9]*.sql; do
    version="$(basename "$migration" .sql)"
    applied="$(psql "$DATABASE_URL_ADMIN" -Atqc "SELECT 1 FROM schema_migrations WHERE version = '$version'")"
    if [[ "$applied" == "1" ]]; then
        continue
    fi
    PGOPTIONS='--client-min-messages=warning' \
    psql "$DATABASE_URL_ADMIN" -v ON_ERROR_STOP=1 -f "$migration"
done
