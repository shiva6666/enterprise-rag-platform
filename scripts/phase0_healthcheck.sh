#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ ! -f .env ]]; then
    echo "Missing .env. Run: cp .env.example .env" >&2
    exit 1
fi

set -a
source .env
set +a

compose=(docker compose --env-file .env -f infra/docker/docker-compose.yml)

echo "== Compose service status =="
"${compose[@]}" ps

echo "== PostgreSQL extensions, roles, and migration =="
"${compose[@]}" exec -T postgres psql \
    -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -v ON_ERROR_STOP=1 \
    -c "SELECT extname FROM pg_extension WHERE extname IN ('vector', 'pgcrypto') ORDER BY extname" \
    -c "SELECT rolname, rolsuper, rolbypassrls FROM pg_roles WHERE rolname IN ('${RAG_ADMIN_USER}', '${RAG_APP_USER}') ORDER BY rolname" \
    -c "SELECT version FROM schema_migrations ORDER BY version"

echo "== SeaweedFS master health =="
curl -fsS "http://127.0.0.1:${SEAWEEDFS_MASTER_PORT:-9333}/cluster/status" >/dev/null

echo "== Redis authentication =="
"${compose[@]}" exec -T redis redis-cli PING | grep -qx PONG

echo "== OpenTelemetry collector health =="
curl -fsS "http://127.0.0.1:${OTEL_HEALTH_PORT:-13133}/" >/dev/null

echo "Phase 0 infrastructure health checks passed."
