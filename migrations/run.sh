#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

set -a
source .env
set +a

for migration in migrations/*.sql; do
    PGOPTIONS='--client-min-messages=warning' \
    psql "$DATABASE_URL_ADMIN" -v ON_ERROR_STOP=1 -f "$migration"
done
