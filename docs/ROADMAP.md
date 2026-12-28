# Enterprise RAG Platform — Staff-Level Implementation Roadmap

> **Goal**: Go from an empty repository to a production-grade, multi-tenant, permission-aware, measurable Enterprise RAG Platform without premature distributed-systems complexity — and without painting yourself into an architectural corner on tenancy, ACLs, identity, or evaluation.

---

## 1. Strategic Build Philosophy

As a Staff-level engineer, your biggest risk on a RAG project isn't picking the wrong vector DB — it's **inverting the build order**:

- **Anti-pattern**: Spend weeks tuning prompts, LangChain abstractions, and chat UI before locking down deterministic IDs, ACL pre-filtering, and an automated retrieval evaluation harness.
- **Staff pattern**: Build a **thin, boring, observable vertical slice** first with **strict invariants baked in on Day 1** (`tenant_id`, `doc_id`, `version`, `chunk_id`, `acl`, `trace_id`, and an eval harness). Swap infrastructure components later only when metrics justify it.

```mermaid
flowchart LR
    P0["Phase 0: Foundations & Contracts (Wk 1)"] --> P1["Phase 1: Core Vertical Slice / MVP (Wk 2-3)"]
    P1 --> P2["Phase 2: Hybrid Retrieval & Evals (Wk 4-5)"]
    P2 --> P3["Phase 3: Hardened Ingestion & Freshness (Wk 6-8)"]
    P3 --> P4["Phase 4: Multi-Tenancy, SSO & Security (Wk 9-11)"]
    P4 --> P5["Phase 5: Prompt Defense, Governance & Observability (Wk 12-13)"]
    P5 --> P6["Phase 6: Scale, Cost & Enterprise GA (Wk 14-16)"]

    style P1 fill:#e8f4fd,stroke:#2b6cb0
    style P2 fill:#e6fffa,stroke:#2c7a7b
    style P4 fill:#fff5f5,stroke:#c53030
    style P6 fill:#f0fff4,stroke:#2f855a
```

### Non-Negotiable Day-1 Invariants
Even in Phase 1 with a single local test tenant, **never** compromise these five contracts:
1. **Every document, chunk, vector, cache key, and log line carries `tenant_id`.** Adding tenancy retroactively requires re-indexing and auditing every query path.
2. **Deterministic composite identifiers**: `doc_id = hash(source_system, source_id)` and `chunk_id = f"{doc_id}#{version}#c{chunk_index:04d}"`. This guarantees idempotent retries and atomic version swaps.
3. **Pre-filtering ACLs in the retriever**, never post-filtering in app code — even if Phase 1 only seeds mock ACL arrays like `["grp:engineering"]`.
4. **Separate retrieval from generation in telemetry and evals.** If an answer is wrong, you must know within 30 seconds whether it was a *retrieval miss* or a *generation failure*.
5. **Strict citation map provenance.** Every `[S#]` marker returned to the UI must resolve to an actually retrieved `chunk_id` in that request's citation map.

---

## 2. Recommended Tech Stack (Pragmatic → Scale Evolution)

The reference diagrams are intentionally vendor-neutral. Start with minimal moving parts; promote components only when scale, latency, or compliance triggers are hit.

| Layer | Phase 1–2 (Low Ops, Fast Iteration) | Phase 3–6 (Scale / Regulated Enterprise) | Upgrade Trigger |
| --- | --- | --- | --- |
| **API / Orchestration** | FastAPI (Python) or NestJS/Fastify (TS) + OpenAPI | Stateless horizontally scaled pods + separate Ingestion worker pool | CPU/memory contention between bulk ingest and online serving |
| **Frontend UI** | Next.js / React with SSE streaming + citation drawer | Same + tenant admin console, connector health, eval dashboard | Enterprise self-service onboarding |
| **Metadata DB** | PostgreSQL 16+ | PostgreSQL (managed RDS/Cloud SQL) with RLS & read replicas | HA, backups, >50M chunk rows |
| **Object Storage** | MinIO (local) / S3 | S3 / GCS / Azure Blob with KMS per-tenant CMKs | Compliance / CMEK / lifecycle policies |
| **Vector Index** | `pgvector` (HNSW) inside Postgres | Qdrant / OpenSearch / Milvus (dedicated cluster) | >5–10M chunks, p95 > 80ms, or heavy filtered ANN contention |
| **Sparse / Keyword Index** | Postgres FTS (`tsvector` + `ts_rank_cd`) or OpenSearch | OpenSearch / Elasticsearch (true BM25 + field weighting + analyzers) | Exact-term recall lag, multi-language stemming, synonym maps |
| **Queue / Workflow** | Redis Streams / BullMQ / Postgres-backed queue | Kafka / SQS + Temporal (for complex connector DAGs & retries) | >100k docs/day, multi-step durable retries, connector backpressure |
| **Parsing / OCR** | `pypdf`/PyMuPDF + `python-docx` + Unstructured/Docling | Dedicated GPU/CPU OCR pool (Docling / Tesseract / Vision LLM fallback) | High volume of scanned PDFs, complex multi-column tables |
| **Embeddings** | Hosted API (`text-embedding-3-small`/`large`, Voyage, Gemini) | Same or self-hosted (TEI + BGE-M3 / E5) for private residency | Data residency forbids egress or embedding cost > GPU cost |
| **Reranker** | Cohere Rerank / Jina Reranker API or local Cross-Encoder (`bge-reranker`) | Dedicated GPU/ONNX reranker service scaled on p95 latency | Rerank p95 > 150–250ms or egress restrictions |
| **LLM Gateway** | Thin internal adapter (LiteLLM / custom interface) | Full gateway: tenant routing, PII redaction, fallback, circuit breakers, cost metering | Multi-model routing, strict egress policy, token billing |
| **Cache** | Redis (embedding cache + tenant/ACL-scoped query cache) | Redis Cluster with strict TTL + event-driven invalidation | Hot repeat queries, embedding cost reduction |
| **Identity** | JWT dev stub matching real claims shape | Auth0 / Entra ID / Okta (OIDC/SAML) + SCIM 2.0 group sync | First external enterprise customer |
| **Observability** | OpenTelemetry → Langfuse / Phoenix / Grafana Tempo | Full OTel stack (Tempo/Jaeger + Prometheus + Loki + SIEM audit sink) | SOC 2 / ISO 27001 / SLA commitments |

> **Recommendation for a Fullstack Staff Engineer**: If you already live in TypeScript, use **Next.js** for the UI + **Python (FastAPI)** for the ingestion/ML/eval workers (Python dominates parsing, Docling, rerankers, RAGAS/eval tooling, and vector SDKs). Communicate via strict JSON/OpenAPI schemas and the queue.

---

## 3. Phased Delivery Plan

### Phase 0 — Foundations, ADRs & Local Dev Harness (Week 1)
**Objective**: Lock contracts, repository layout, and local infra so every subsequent phase plugs into clean boundaries.

- **Read first**: [`00-architecture-overview.md`](concepts/00-architecture-overview.md), [`templates/schemas.md`](templates/schemas.md), [`templates/adr-template.md`](templates/adr-template.md)
- **Deliverables**:
  - [x] Monorepo structure: `apps/web`, `apps/api`, `services/ingest-worker`, `services/evals`, `packages/contracts`, `infra/docker`
  - [x] `docker-compose.yml` bringing up Postgres (`pgvector`), SeaweedFS (S3-compatible object storage), Redis, and OpenTelemetry collector
  - [x] Initial ADRs completed: Vector store, Tenant isolation model (start with shared index + enforced filter wrapper), Fusion algorithm (RRF), Embedding model + dim, Chunking baseline
  - [x] Database migration for `tenants`, `sources`, `documents`, `document_versions`, `chunks`, `ingestion_jobs`, `audit_events`, including RLS, tenant policies, and security-field propagation
  - [x] Repository/data-access layer wrapper that **requires** `TenantContext` on every read/write method
- **Exit Gate**: [x] `docker compose up` + migrations + healthcheck tests pass; tests prove querying without `TenantContext` fails loudly.

**Phase 0 implementation notes:**

- The supported local interpreter range is Python 3.13–3.14; Python 3.14 is the default selected by [`.python-version`](../.python-version).
- Deterministic identifiers, ACL hashes, metadata envelopes, chunk records, citation records, and tenant context live in [`packages/contracts`](../packages/contracts).
- The API repository wrapper applies `SET LOCAL app.current_tenant_id` and `SET LOCAL app.current_user_id` inside every tenant transaction, with ACL pre-filtering using the user plus group principals.
- Run the complete setup and validation flow in [`README.md`](../README.md#run-phase-0-locally-step-by-step).

---

### Phase 1 — Thin Vertical Slice / Internal MVP (Weeks 2–3)
**Objective**: Upload/ingest local PDF/MD/DOCX files → parse → chunk → embed → store all 5 artifacts → query with ACL pre-filtering → grounded streamed answer with clickable citations.

- **Read first**: [`02-parsing-ocr-normalization-and-chunking.md`](concepts/02-parsing-ocr-normalization-and-chunking.md), [`03-embeddings-and-storage-topology.md`](concepts/03-embeddings-and-storage-topology.md), [`05-reranking-context-assembly-and-citations.md`](concepts/05-reranking-context-assembly-and-citations.md)
- **Deliverables**:
  - [x] File upload ingestion endpoint: validates magic bytes, size limits, computes `sha256` `content_hash`, persists raw bytes in S3/SeaweedFS
  - [x] Basic pipeline: text extraction (PDF, DOCX, Markdown, HTML), Unicode NFC normalization, heading-aware Markdown chunking + title context + overlap
  - [x] Deterministic `doc_id`, `version`, `chunk_id` + metadata envelope persisted through every stage
  - [x] Batch embedding service with exponential backoff + model name/version/dim stamped on every vector
  - [x] Online `/v1/chat` & `/v1/chat/stream` endpoints: JWT dev stub → `TenantContext` → dense vector search with pre-filter (`tenant_id`, `acl`, `classification`) → top-8 context builder with citation map `[S1..S8]` → LLM call with delimited `<evidence>` block → SSE streaming
  - [x] Citation validator stripping any invented `[S#]` not present in the citation map
  - [x] Minimal Next.js UI: document uploader + chat pane with inline `[S1]` pills opening the exact source excerpt & page number
- **Exit Gate**: [x] End-to-end test uploads 20 diverse enterprise docs (PDF, DOCX, Markdown, HTML) tagged with 2 mock groups (`grp:finance`, `grp:eng`); user in `grp:eng` **never** retrieves or sees references to `grp:finance` docs, even when asking directly about their exact title.

---

### Phase 2 — Hybrid Retrieval, Reranking & Evaluation Harness (Weeks 4–5)
**Objective**: Build the **quality engine**. Never tune chunking, prompts, or models on vibes again.

- **Read first**: [`04-query-pipeline-and-hybrid-retrieval.md`](concepts/04-query-pipeline-and-hybrid-retrieval.md), [`05-reranking-context-assembly-and-citations.md`](concepts/05-reranking-context-assembly-and-citations.md), [`07-scaling-freshness-evaluation-and-observability.md`](concepts/07-scaling-freshness-evaluation-and-observability.md)
- **Deliverables**:
  - [ ] Sparse/keyword branch (OpenSearch BM25 or Postgres FTS) running **in parallel** with dense vector branch via `asyncio.gather` / `Promise.all`
  - [ ] Same compiled pre-filter pushed into **both** dense and sparse branches
  - [ ] Retrieval fusion module implementing **RRF (`k=60`)** (and optional weighted min-max fusion flag for A/B comparison)
  - [ ] Cross-encoder reranker step (`top-40 → top-8`) with near-duplicate suppression + confidence threshold
  - [ ] Multi-turn follow-up resolution (rewrite contextual follow-ups like *"what about the previous policy?"* into standalone queries using recent conversation turns)
  - [ ] Token-budgeted context assembly (e.g., 3.5k evidence budget), relevance/document ordering, and ACL defense-in-depth re-check right before prompt assembly
  - [ ] **5 fallback paths** implemented explicitly (no docs, low confidence, access denied, contradictory evidence, out-of-KB)
  - [ ] **Golden Evaluation Suite (`services/evals`)**: 50–100 curated `(question, relevant_chunk_ids, expected_answer, acl_context)` tuples covering exact codes (`EXP-2026`), paraphrases, multi-doc synthesis, stale versions, and unanswerable questions
  - [ ] Automated metrics runner computing `Recall@5/20/50`, `Precision@K`, `MRR`, `NDCG@10`, plus LLM-as-judge `Faithfulness`, `Citation Correctness`, `Unsupported-Claim Rate`
  - [ ] User feedback capture (thumbs up/down + reason) stored with `trace_id` for triage into the golden dataset
- **Exit Gate**: Hybrid + Rerank demonstrates measurable lift in `Recall@20` and `MRR` over dense-only baseline on the golden set; eval suite runs as a repeatable CLI / CI gate with diff report.
- **CI Output**: Report absolute metrics and a diff against the accepted baseline, with separate slices for exact codes, paraphrases, multi-hop questions, stale versions, and ACL adversarial cases.

---

### Phase 3 — Hardened Ingestion, Connectors & Freshness Engine (Weeks 6–8)
**Objective**: Move from manual file upload to automated, reliable, zero-gap enterprise synchronization.

- **Read first**: [`01-connectors-ingestion-and-idempotency.md`](concepts/01-connectors-ingestion-and-idempotency.md), [`02-parsing-ocr-normalization-and-chunking.md`](concepts/02-parsing-ocr-normalization-and-chunking.md)
- **Deliverables**:
  - [ ] Pluggable Connector SDK (`list_changes(cursor)`, `fetch_content(source_id)`, `fetch_acls(source_id)`, `healthcheck()`)
  - [ ] First 2 real connectors (e.g., Google Drive or SharePoint + Confluence/Notion or Git/Markdown repo) using read-only OAuth/service accounts + vault-managed secrets
  - [ ] Document lifecycle state machine (`DISCOVERED → INGESTING → PROCESSING → CHUNKING → EMBEDDING → INDEXED`, `FAILED`, `RETRYING`, `DELETED`, `SUPERSEDED`)
  - [ ] Message queue with exponential retry queue + Dead-Letter Queue (DLQ) + admin replay endpoint
  - [ ] OCR + table-aware extraction branch triggered automatically when PDF text layer is missing/low-density
  - [ ] **Atomic version swap**: v8 chunks are upserted and verified `INDEXED` *before* v7 chunks are deleted and marked `SUPERSEDED` (zero unsearchable window)
  - [ ] **Delete fan-out**: source deletion removes metadata chunks, vector records, keyword records, invalidates caches, and honors object-store retention policy
  - [ ] **ACL-only fast path**: permission changes update `acl` metadata across every index without paying to re-embed text
  - [ ] **Reconciliation loop**: periodic job diffing source listing (IDs + versions + ACL hashes) vs metadata DB & search indices to auto-heal drift
  - [ ] **Blue/Green embedding re-index workflow** (test switching embedding model `v1 → v2` via index alias with zero downtime)
- **Exit Gate**: Chaos test kills a worker mid-embedding, updates a live doc v1→v2, removes a user's group access, and deletes a doc. After retries + sync, zero duplicates exist, deleted doc returns 0 hits, revoked user gets 0 hits, and v2 answers cleanly with zero downtime.

---

### Phase 4 — Multi-Tenancy, Enterprise Identity & Access Control (Weeks 9–11)
**Objective**: Make the platform genuinely safe for multiple competing enterprise organizations.

- **Read first**: [`06-multitenancy-identity-and-security.md`](concepts/06-multitenancy-identity-and-security.md)
- **Deliverables**:
  - [ ] Tenant onboarding & `Organization Service` (plans, quotas, connector configs, model allowlist, chunking overrides, residency flag)
  - [ ] Tenant Isolation Strategy abstraction supporting:
    - Shared index + enforced filter (default/standard tier)
    - Dedicated namespace/collection per tenant (business tier)
    - Dedicated DB/index cluster per tenant (regulated tier)
  - [ ] OIDC/SAML SSO integration (Entra ID / Okta / Google Workspace) + token verification middleware
  - [ ] SCIM 2.0 / Directory sync for users, nested groups, and deprovisioning (leavers)
  - [ ] Access Control Service unifying RBAC (reader/admin), ABAC (department/region/clearance), and inherited document ACLs
  - [ ] **Tenant- + ACL-scoped caching** in Redis (`sha256(tenant_id, canonical_acl_hash, query_hash, model_version)`) + invalidation on ACL/doc change
  - [ ] Per-tenant rate limiting, token quotas, and usage metering ledger (queries, tokens, docs, storage GB)
  - [ ] **Data classification & 3rd-party LLM egress policy**: route `CONFIDENTIAL`/`RESTRICTED` chunks strictly to self-hosted or zero-retention private endpoints; PII detection/redaction at ingestion and pre-egress
  - [ ] Automated cross-tenant penetration test suite (attempts IDOR, missing filter, cache collision, prompt-extracted metadata, log leakage)
- **Exit Gate**: 100% pass on cross-tenant isolation & ACL revocation regression suite; a revoked user cannot retrieve cached or indexed fragments within the defined permission-sync lag SLO (e.g., `< 5 min` for webhook, `< 15 min` for poll).

---

### Phase 5 — Prompt Injection Defense, Governance & Full Observability (Weeks 12–13)
**Objective**: Assume documents are adversarial and production will fail at 3 AM.

- **Read first**: [`06-multitenancy-identity-and-security.md`](concepts/06-multitenancy-identity-and-security.md), [`07-scaling-freshness-evaluation-and-observability.md`](concepts/07-scaling-freshness-evaluation-and-observability.md)
- **Deliverables**:
  - [ ] Prompt-injection content scanner (ingestion-time tagging + query-time scoring → flag, downrank, or quarantine)
  - [ ] Hardened instruction/data separation in prompt templates + adversarial red-team test cases in `services/evals`
  - [ ] Tool authorization gate (if adding agentic tools later): read-only by default, policy checked against **user identity**, never document instructions, explicit confirmation for side effects
  - [ ] Full OpenTelemetry distributed trace per query (`trace_id` spanning query transform → ACL filter → parallel vector + keyword → fusion → rerank → context assembly → LLM → validation)
  - [ ] Privacy-safe telemetry scrubbing: traces store `chunk_id`s, scores, and timings — **never** restricted chunk text
  - [ ] Immutable security audit log (who queried what, which `doc_id`s were accessed/denied, tool blocks, egress decisions)
  - [ ] Dashboards & alerts: Ingestion lag, DLQ depth, permission sync lag, TTFT p95/p99, retrieval latency, cost per query per tenant, citation validation failure rate
  - [ ] Stage-by-stage debugging CLI/UI inspector: paste a `trace_id` to see what survived each stage (`indexed → dense top-50 → sparse top-50 → fused top-40 → reranked top-8 → cited`)
- **Exit Gate**: Red-team prompt-injection suite cannot exfiltrate unauthorized chunks or bypass tool policy; on-call runbook lets an engineer diagnose any bad answer in < 2 minutes from a `trace_id`.

---

### Phase 6 — Two-Plane Scaling, Cost Optimization & Enterprise GA (Weeks 14–16)
**Objective**: Hit latency, throughput, unit-economics, and compliance targets under production load.

- **Read first**: [`07-scaling-freshness-evaluation-and-observability.md`](concepts/07-scaling-freshness-evaluation-and-observability.md)
- **Deliverables**:
  - [ ] Split scaling pools:
    - **Ingestion plane** (autoscaled on queue depth; capped by embedding API rate limits; bulk reindex isolated from live traffic)
    - **Serving plane** (stateless API HPA; dedicated vector/sparse clusters; GPU/CPU reranker pool scaled on latency; LLM gateway circuit breakers & fallbacks)
  - [ ] Load test simulating concurrent bulk re-index of 50k docs *while* serving 100 RPS online queries — verify serving p95 stays within SLO
  - [ ] Cost-per-query optimization: embedding cache, semantic/exact cache evaluation, model tiering (small LLM for query rewriting/classification, frontier LLM for complex synthesis), chunk token budget tuning
  - [ ] Per-tenant KMS encryption, retention policy enforcement (TTL purge), access review export, and region pinning verification
  - [ ] Disaster recovery drill: restore metadata DB + object store + rebuild vector/keyword indices from scratch (prove indices are truly derived/rebuildable!)
  - [ ] CI/CD quality gates: block deploys if golden eval `Recall@20` or `Faithfulness` drops below baseline threshold
- **Exit Gate**: Target SLOs validated under load test (example targets: **TTFT p95 < 1.2s**, **retrieval + rerank p95 < 350ms**, **permission sync lag < 5m**, **citation validity > 99%**, **Recall@20 ≥ 0.90**, **0 cross-tenant leaks**).

---

## 4. Critical Path & Risk Register

| Risk | Likelihood | Impact | Mitigation (Built Into Roadmap) |
| --- | --- | --- | --- |
| **ACL / tenant data leak via missing filter or cache collision** | Medium | Catastrophic | Mandatory `TenantContext` wrapper (P0), pre-filter pushdown in both branches (P2), ACL re-check before prompt (P2), tenant+ACL hash in Redis key (P4), automated pen-test suite (P4) |
| **Ghost/deleted/stale docs cited by LLM** | High | High | Atomic version swap (P3), delete fan-out across all 5 artifacts + cache (P3), reconciliation drift job (P3), freshness SLO alert (P5) |
| **Unmeasured "vibe-driven" quality regressions** | High | High | Build golden eval set in P2 *before* optimizing chunking/prompts/models; run in CI on every change |
| **Embedding model upgrade breaks live search** | Medium | High | Store `model_name + version + dim` on every vector (P1); blue/green index alias swap workflow rehearsed in P3 |
| **Noisy-neighbor bulk reindex starves chat latency** | High | Medium | Independent Ingestion vs Serving pools + queues + connection pool separation (P3/P6) |
| **Indirect prompt injection hijacks outputs/tools** | Medium | High | Strict XML/delimiter data separation, scanning, read-only default tools, user-identity tool auth (P5) |
| **Over-engineering infra before product-market fit** | High | Medium | Start with Postgres+`pgvector`+Redis+MinIO in P0–P2; trigger dedicated clusters strictly by measured thresholds |
| **Runaway LLM / embedding API costs** | Medium | Medium | Batching, embedding cache, per-tenant quotas/metering, model tiering, strict evidence token budget |

---

## 5. Weekly Self-Study + Build Cadence

| Week | Read | Build | Prove It |
| --- | --- | --- | --- |
| 1 | `00`, `schemas.md`, `adr-template.md` | Phase 0 scaffold & DB schema | Tenantless query fails unit test |
| 2–3 | `02`, `03`, `05` | Phase 1 vertical slice | 2-group mock ACL demo + clickable citations |
| 4–5 | `04`, `05`, `07` (evals) | Phase 2 hybrid + rerank + evals | Report: Hybrid+Rerank vs Dense-only `Recall@20`/`MRR` |
| 6–8 | `01`, `02` | Phase 3 connectors + freshness | Worker-kill, v1→v2 swap, delete, ACL-revoke chaos test |
| 9–11 | `06` | Phase 4 multi-tenancy + SSO + SCIM | Automated cross-tenant & cache-poisoning test suite |
| 12–13 | `06` (injection), `07` (OTel) | Phase 5 defense + telemetry | Trace waterfall debugging + red-team injection report |
| 14–16 | `07` (scaling) | Phase 6 load test + DR + GA | Bulk ingest under live RPS + full index rebuild from S3/DB |
