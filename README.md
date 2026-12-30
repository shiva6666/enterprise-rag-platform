# Enterprise RAG Platform — Architecture, Concepts & Build Roadmap

> **Audience**: Staff-level Fullstack Engineer (15+ YoE) building a production-grade, multi-tenant, permission-aware Enterprise Retrieval-Augmented Generation (RAG) platform from zero to GA.
>
> **Core Principle**: Skip the "hello world PDF chatbot" abstractions. Treat RAG as a **distributed information retrieval + security + systems engineering** problem where the LLM is just the final synthesis layer.

---

## Documentation Map

Start with the **Roadmap** to sequence your build, then read the **Concept Guides** in order — each maps directly to specific boxes on the three reference architecture diagrams in [`docs/assets/`](docs/assets/).

### Planning & Architecture
| Document | Purpose | Key Diagrams Covered |
| --- | --- | --- |
| [`docs/ROADMAP.md`](docs/ROADMAP.md) | Phased Staff-level build roadmap (Phase 0 → Phase 6), tech-stack trade-offs, MVP/V1/GA exit gates, risk register, and sprint-level deliverables | All (1/3, 2/3, 3/3) |
| [`docs/concepts/00-architecture-overview.md`](docs/concepts/00-architecture-overview.md) | End-to-end mental model, the 3 planes (Ingestion, Serving, Governance), core invariants, failure taxonomy, and cross-diagram trace | All (1/3, 2/3, 3/3) |

### Phase Learning & Interview Guides
| Guide | Covers | Includes |
| --- | --- | --- |
| [`docs/concepts/00-architecture-overview-learning.md`](docs/concepts/00-architecture-overview-learning.md) | Day 0 + Phase 0 (tenancy, `FORCE RLS`, triggers, roles, ADRs, concurrent CAS versioning) | Mermaid + ER diagrams, exact entry points, 16 Staff Level QA, active recall drill, break-it lab, 60s pitch |
| [`docs/concepts/11-architecture-overview-learning.md`](docs/concepts/11-architecture-overview-learning.md) | Phase 1 (upload validation, parsing, chunking, embeddings, `hnsw.iterative_scan`, citations, egress, Next.js SSE UI) | Sequence + state diagrams, sizing math, exact entry points, 10 Staff Level QA, 3 AM failure modes, active recall drill, 60s pitch |

### Deep-Dive Concept Guides
| # | Document | Topics Covered | Diagram Sections |
| --- | --- | --- | --- |
| 01 | [`docs/concepts/01-connectors-ingestion-and-idempotency.md`](docs/concepts/01-connectors-ingestion-and-idempotency.md) | Connectors, incremental cursors, webhooks, CDC, deterministic IDs, state machine, idempotent upserts, DLQ, blue/green version swap, delete fan-out, ACL propagation, reconciliation | Diagram 1: A, B, G, H · Diagram 3: E |
| 02 | [`docs/concepts/02-parsing-ocr-normalization-and-chunking.md`](docs/concepts/02-parsing-ocr-normalization-and-chunking.md) | Magic bytes, malware/quarantine, layout-aware parsing, OCR routing, Unicode NFC & boilerplate removal, metadata envelope, 6 chunking strategies compared, chunk record anatomy, parent-child chunking | Diagram 1: C, D |
| 03 | [`docs/concepts/03-embeddings-and-storage-topology.md`](docs/concepts/03-embeddings-and-storage-topology.md) | Vector geometry (cosine/dot/L2), embedding batching & rate limits, model versioning & blue/green re-index, HNSW/IVF ANN internals, inverted index & BM25 intuition, the **5 distinct storage artifacts** | Diagram 1: E, F |
| 04 | [`docs/concepts/04-query-pipeline-and-hybrid-retrieval.md`](docs/concepts/04-query-pipeline-and-hybrid-retrieval.md) | Gateway auth/tenant resolution, multi-turn follow-up resolution, query rewriting/expansion/HyDE trade-offs, pre-filter ACL compilation, parallel dense + sparse retrieval, score incomparability, **worked RRF & weighted fusion math** | Diagram 2: A, B, C, D, E |
| 05 | [`docs/concepts/05-reranking-context-assembly-and-citations.md`](docs/concepts/05-reranking-context-assembly-and-citations.md) | Bi-encoder vs cross-encoder, LLM rerankers, dedupe, ACL defense-in-depth re-check, token budgeting, "lost in the middle", citation map, prompt isolation, grounded generation, citation validation, SSE streaming, 5 fallback paths | Diagram 2: F, G, H, I, J |
| 06 | [`docs/concepts/06-multitenancy-identity-and-security.md`](docs/concepts/06-multitenancy-identity-and-security.md) | 3 tenant isolation models, 6 tenant boundaries, SSO (OIDC/SAML), SCIM sync, RBAC/ABAC/doc ACLs, 6 trust boundaries, KMS/TLS/PII/residency, 3rd-party LLM egress policy, **prompt injection defense-in-depth** & tool auth | Diagram 3: A, B, C, D |
| 07 | [`docs/concepts/07-scaling-freshness-evaluation-and-observability.md`](docs/concepts/07-scaling-freshness-evaluation-and-observability.md) | Independent Ingestion vs Serving scaling, tenant+ACL-scoped Redis caching, freshness SLIs/SLOs, **offline & online evals** (worked `Recall@K`, `Precision@K`, `MRR`, `NDCG`, faithfulness, citation correctness), OTel trace waterfall, stage-by-stage debugging | Diagram 3: E, F, G, H |

### Implementation Templates
| Document | Purpose |
| --- | --- |
| [`docs/templates/schemas.md`](docs/templates/schemas.md) | Canonical Postgres + `pgvector` DDL, metadata envelope, chunk & citation JSON schemas, OpenSearch & Qdrant mappings, and TypeScript API contracts |
| [`docs/templates/adr-template.md`](docs/templates/adr-template.md) and [`docs/adrs/README.md`](docs/adrs/README.md) | Staff-level ADR template and accepted Phase 0/1 architecture decisions |

---

## Reference Architecture Diagrams

### 1/3 — Document Ingestion + Knowledge Indexing (Offline / Async Plane)
![Document Ingestion and Knowledge Indexing](docs/assets/diagram-1-ingestion-indexing.jpg)

### 2/3 — Hybrid Retrieval, Reranking + Grounded Generation (Online Serving Plane)
![Hybrid Retrieval, Reranking and Grounded Generation](docs/assets/diagram-2-retrieval-generation.jpg)

### 3/3 — Security, Governance, Infrastructure + Observability (Cross-Cutting Plane)
![Security, Governance, Infrastructure and Observability](docs/assets/diagram-3-security-governance-observability.jpg)

---

## Suggested Reading Order

- **If you want the big picture first (30 min)**: `00-architecture-overview.md` → `ROADMAP.md`
- **Before writing your ingestion pipeline**: `01` → `02` → `03` → `templates/schemas.md`
- **Before writing your query/chat API**: `04` → `05` → `07` (eval section)
- **Before onboarding a second enterprise tenant**: `06` → `07` (scaling & observability) → `templates/adr-template.md`

---

## Documentation Contract

- The three files in [`docs/assets/`](docs/assets/) are the **visual source of truth**. Concept guides expand the architecture shown in those diagrams; the implementation schemas and roadmap must match them.
- The reference architecture uses **logical artifacts and planes**, not a required vendor deployment. PostgreSQL, S3, Redis, OpenSearch, and Qdrant are baseline candidates; every component is replaceable behind repository interfaces.
- The examples are not universal sizing targets. Evaluate chunk size, RRF weight, isolation tier, cache TTL, reranker threshold, and service thresholds against your corpus and golden dataset.
- All identity fields in examples are derived from verified sessions or workload identities. Never accept `tenant_id`, `user_id`, `groups`, or `acl` from an application request body.
- Numbers labeled as targets are staff-level starting hypotheses, not production guarantees. Record measured baselines and tighten them by tenant tier and workload.

## Run Phase 0 Locally (Step by Step)

This section is the reproducible Phase 0 bootstrap. It starts the local dependencies, applies the tenant-safe database schema, and runs the contract, repository, lint, type, and lockfile checks.

### Prerequisites
- Docker + Docker Compose v2+
- [`uv`](https://docs.astral.sh/uv/) (Python `3.14` is the default development interpreter; Python `3.13` and `3.14` are supported)
- Python 3.13 or 3.14 available to `uv` (the repository pins the default through [`.python-version`](.python-version))
- `psql` CLI client (used by [`migrations/run.sh`](migrations/run.sh)); it is also available inside the Postgres container
- `curl` and `redis-cli` for the optional manual checks

Check the tools before starting:
```bash
docker --version
docker compose version
uv --version
python3 --version
psql --version
```

If `uv` is not found, install the official user-local CLI and start a new shell:
```bash
curl -LsSf https://astral.sh/uv/install.sh -o /tmp/uv-install.sh
sh /tmp/uv-install.sh
exec zsh
```

### 1. Clone and select the repository

Run all commands from the repository root:
```bash
cd /home/shiv/workspace/enterprise-rag-platform
git switch main
```

If you are intentionally working from another branch, keep it checked out; the setup commands are branch-independent.

### 2. Configure the environment
```bash
cp .env.example .env
```

Review the generated values before starting services. The local defaults are safe for development, but replace them for any shared machine:
```bash
sed -n '1,220p' .env
```

> **Port conflict tip**: If `127.0.0.1:6379` is already in use, change both `REDIS_PORT=6380` and the host port in `REDIS_URL` inside `.env`. The URL must continue to use the host port (`6380`), while the Compose container still listens on Redis port `6379` internally.

### 3. Create or repair the Python environment

The workspace environment is created and managed by `uv`:
```bash
uv venv --python 3.14
uv sync --all-packages
```

If an older or broken environment is already present, recreate only the repository-local environment and sync again:
```bash
rm -rf .venv
uv venv --python 3.14
uv sync --all-packages
```

Confirm the interpreter and workspace packages:
```bash
./.venv/bin/python --version
uv pip list --python .venv/bin/python
```

### 4. Start local infrastructure

Start the four Phase 0 services in the background:
```bash
docker compose --env-file .env -f infra/docker/docker-compose.yml up -d
docker compose --env-file .env -f infra/docker/docker-compose.yml ps
```

Wait until Postgres, SeaweedFS, and Redis report `healthy`. The OpenTelemetry collector exposes an HTTP health endpoint but does not report a Docker health status in this Compose file.

The stack is deliberately bound to `127.0.0.1`; it is not intended to be reachable from the LAN.

### 5. Apply database migrations

Run the migration as `rag_admin` (the schema owner). It creates the seven tenant-scoped tables, enables and forces RLS, creates tenant policies, and keeps document security fields synchronized into chunks:
```bash
bash migrations/run.sh
```

Re-running is safe: applied versions are tracked in `schema_migrations`. To inspect the result:
```bash
docker compose --env-file .env -f infra/docker/docker-compose.yml exec postgres \
  psql -U postgres -d rag_platform -c \
  "SELECT version, applied_at FROM schema_migrations ORDER BY version;"
```

### 6. Run the Phase 0 infrastructure health check

The helper checks Compose status, Postgres extensions and roles, applied migrations, SeaweedFS, Redis authentication, and the OTel health endpoint. Run it after migrations so `schema_migrations` exists:
```bash
./scripts/phase0_healthcheck.sh
```

If you used a non-default port through a one-off shell override, preserve it when calling the script, for example `REDIS_PORT=6380 ./scripts/phase0_healthcheck.sh`.

### 7. Run the full Phase 0 validation suite

Load `.env` into the shell so the live RLS integration test connects as `rag_app`, which is `NOSUPERUSER` and `NOBYPASSRLS`:
```bash
set -a
source .env
set +a

uv run pytest -v
uv run ruff check .
MYPYPATH=packages/contracts/src:apps/api/src:services/ingest-worker/src:services/evals/src \
  uv run mypy \
  packages/contracts/src/rag_contracts apps/api/src/rag_api \
  services/ingest-worker/src/rag_ingest services/evals/src/rag_evals
uv lock --check
```

Expected results are all tests passing, no Ruff findings, no mypy findings, and `uv lock --check` completing without changes. The tests cover deterministic contract IDs and envelopes, tenant context behavior, and the PostgreSQL RLS repository integration.

### 8. Inspect or stop the stack

Useful diagnostics:
```bash
docker compose --env-file .env -f infra/docker/docker-compose.yml logs --tail=100 postgres
docker compose --env-file .env -f infra/docker/docker-compose.yml logs --tail=100 redis
docker compose --env-file .env -f infra/docker/docker-compose.yml ps
```

### Tear Down / Reset
```bash
# Stop containers (keep volumes/data)
docker compose --env-file .env -f infra/docker/docker-compose.yml down

# Full wipe (deletes local DB/object-store/Redis data and re-runs postgres/init/01-init-roles.sh on next up)
# Use this only when you explicitly want a clean local Phase 0 database.
docker compose --env-file .env -f infra/docker/docker-compose.yml down -v
```

### Common fixes

- **`uv` is not found:** install it with the official installer shown in the prerequisites, then start a new shell. `uv` is a host CLI and is not normally placed inside `.venv/bin/`.
- **`uv sync` says a package is not a workspace member:** ensure the package is listed in the root `tool.uv.workspace.members` and run `uv sync --all-packages` from the repository root.
- **`ModuleNotFoundError: rag_contracts...`:** run `uv sync --all-packages`; the API declares the local `rag-contracts` workspace dependency.
- **Broken `.venv`:** remove only `.venv`, recreate it with `uv venv --python 3.14`, then run `uv sync --all-packages`.
- **Redis port collision:** update `REDIS_PORT` and the host port in `REDIS_URL` in `.env`, then recreate the Redis service with `docker compose --env-file .env -f infra/docker/docker-compose.yml up -d redis`.
- **Migration connection failure:** verify Postgres is healthy with `docker compose --env-file .env -f infra/docker/docker-compose.yml ps`, then rerun `bash migrations/run.sh`.

---

## Run the Full Stack with Docker

From the repository root, create and review the local environment file, then build and start the application and its dependencies:

```bash
cp .env.example .env
# Review local development credentials in .env before starting.
make up
```

`make up` combines the infrastructure and application Compose files. It builds the API, ingestion-worker, and web images; starts PostgreSQL, SeaweedFS, Redis, and the OTel collector; applies pending migrations; seeds the local `t_dev` tenant; and starts the API, worker, and web app. The migration and seed services are one-shot jobs and exit successfully after completing.

| App service | Local URL / role |
| --- | --- |
| `api` | `http://127.0.0.1:8000`; FastAPI service, with a readiness check |
| `web` | `http://127.0.0.1:3000`; Next.js standalone production server |
| `ingest-worker` | Background ingestion worker; no host port |

Application and infrastructure host ports bind to loopback. This is a **local development stack**, not a production deployment: it seeds `t_dev` and enables the development JWT endpoint. Do not expose it to a shared network or use the sample credentials for production.

```bash
make ps       # show all services, including completed migration/seed jobs
make logs     # follow API, worker, and web logs
make down     # stop the full stack; keep database/object-store/Redis volumes
```

`make logs` covers the application services. For infrastructure logs and health checks, see [infra/docker/README.md](infra/docker/README.md). To use the Phase 0 infrastructure-only setup instead, follow steps 4–6 above; that path starts dependencies and applies migrations manually.

Stop any API or UI you started outside Docker before running `make up`, as they use the same host ports.

## Run Phase 1 Locally (API + Worker + Next.js UI)

No external LLM or embedding API key is required for the local vertical slice: Phase 1 defaults to deterministic `1024`-d L2-normalized embeddings and a strictly grounded extractive synthesizer that cites `[S#]` markers. Set `EMBEDDING_BASE_URL` / `EMBEDDING_API_KEY` and `LLM_BASE_URL` / `LLM_API_KEY` in `.env` (and set `tenants.allow_external_llm = true` for that tenant) to route to OpenAI-compatible endpoints.

```bash
# 1. Seed the local dev tenant once (as rag_admin)
set -a && source .env && set +a
psql "$DATABASE_URL_ADMIN" -c "BEGIN; SELECT set_config('app.current_tenant_id', 't_dev', true); INSERT INTO tenants (tenant_id, display_name) VALUES ('t_dev', 'Local Dev') ON CONFLICT DO NOTHING; COMMIT;"

# 2. Terminal A — Plane 2: FastAPI upload & SSE chat API (:8000)
set -a && source .env && set +a
uv run uvicorn rag_api.main:app --host 127.0.0.1 --port 8000 --reload

# 3. Terminal B — Plane 1: Async ingestion worker (drains ingestion_jobs)
set -a && source .env && set +a
WORKER_TENANT_IDS=t_dev uv run python -m rag_ingest.worker

# 4. Terminal C — Next.js UI (:3000)
npm --prefix apps/web run dev
```

Open `http://localhost:3000` to switch between `grp:eng` and `grp:finance` dev JWT personas, upload PDF/DOCX/MD/HTML documents, ask questions over SSE, and click inline `[S1]` citation pills to inspect exact page provenance.

### Validate Phase 1
```bash
set -a && source .env && set +a
uv run pytest -v
uv run ruff check .
uv run mypy -p rag_contracts -p rag_api -p rag_ingest -p rag_evals
uv lock --check
npm --prefix apps/web run typecheck && npm --prefix apps/web run build
```
