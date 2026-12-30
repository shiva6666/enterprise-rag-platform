# infra/docker — Local Development Stack

`docker-compose.yml` defines the four infrastructure services used by the local development setup:

| Service | Image | Host Port (`127.0.0.1` only) | Role |
| --- | --- | --- | --- |
| `postgres` | `pgvector/pgvector:0.8.1-pg16` | `5432` | Metadata DB (SOR) + `pgvector` HNSW + `tsvector` FTS |
| `seaweedfs` | `chrislusf/seaweedfs:4.59` | `8333` (S3), `8888` (Filer), `9333` (Master) | S3-compatible persistent object store *(replaces MinIO after public Docker Hub deprecation)* |
| `redis` | `redis:7.4-alpine` | `6379` | Cache + lightweight job queue (AOF on, `noeviction`) |
| `otel-collector` | `otel/opentelemetry-collector-contrib:0.167.0` | `4317` (gRPC), `4318` (HTTP), `13133` (health) | Vendor-neutral telemetry sink (`debug` stdout exporter) |

The companion `docker-compose.app.yml` adds the API, ingestion worker, web app, and one-shot migration and dev-tenant seed jobs. For the complete stack, use the repository-root [Makefile](../../Makefile):

```bash
cp .env.example .env
# Review the development credentials in .env.
make up
make ps
```

The full stack binds its API and web ports to `127.0.0.1:8000` and `127.0.0.1:3000`. The API receives the Compose-internal SeaweedFS and OTel URLs; host-side loopback URLs are not used from inside the API container. `make up` applies migrations and seeds `t_dev` before starting the API and worker. This configuration enables the development JWT endpoint and is for local use only.

Use `make logs` for API, worker, and web output. To stop the complete stack while keeping data volumes, run `make down`. The `make ps` output also lists the migration and seed jobs after they complete.

## Quick Start

The commands below start **only the infrastructure layer**. They are useful for Phase 0 or when running the API and UI directly on the host.

```bash
# 1. Create local env file (gitignored)
cp .env.example .env

# 2. Start the infrastructure services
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

These direct commands target only the infrastructure Compose file. If you started the full application stack with `make up`, use `make down` so application containers are stopped too. To intentionally wipe all data for the complete stack:

```bash
docker compose --env-file .env \
  -f infra/docker/docker-compose.yml \
  -f infra/docker/docker-compose.app.yml down -v
```
