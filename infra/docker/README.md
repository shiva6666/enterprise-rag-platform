# infra/docker — Local Development Stack (Phase 0–2)

Minimal 4-service stack keeping early ops tiny while preserving every production boundary:

| Service | Image | Host Port (`127.0.0.1` only) | Role |
| --- | --- | --- | --- |
| `postgres` | `pgvector/pgvector:pg16` | `5432` | Metadata DB (SOR) + `pgvector` HNSW + `tsvector` FTS |
| `seaweedfs` | `chrislusf/seaweedfs:4.59` | `8333` (S3), `8888` (Filer), `9333` (Master) | S3-compatible persistent object store *(replaces MinIO after public Docker Hub deprecation)* |
| `redis` | `redis:7.4-alpine` | `6379` | Cache + lightweight job queue (AOF on, `noeviction`) |
| `otel-collector` | `otel/opentelemetry-collector-contrib:0.167.0` | `4317` (gRPC), `4318` (HTTP), `13133` (health) | Vendor-neutral telemetry sink (`debug` stdout exporter) |

## Quick Start

```bash
# 1. Create local env file (gitignored)
cp .env.example .env

# 2. Start all services
docker compose --env-file .env -f infra/docker/docker-compose.yml up -d

# 3. Check container status
docker compose --env-file .env -f infra/docker/docker-compose.yml ps
```

## Verify Every Service

```bash
# Postgres extensions + non-superuser RLS roles
docker compose --env-file .env -f infra/docker/docker-compose.yml exec postgres \
  psql -U postgres -d rag_platform -c "\dx" -c "\du"

# SeaweedFS cluster status & S3 gateway reachable
curl -fsS http://127.0.0.1:9333/cluster/status

# Redis auth + PING
docker compose --env-file .env -f infra/docker/docker-compose.yml exec redis \
  redis-cli PING

# OTel collector health check
curl -fsS http://127.0.0.1:13133/
```

## Tear Down / Reset

```bash
# Stop (keep data volumes)
docker compose --env-file .env -f infra/docker/docker-compose.yml down

# Full wipe (also re-runs postgres/init/01-init-roles.sh on next up!)
docker compose --env-file .env -f infra/docker/docker-compose.yml down -v
```
