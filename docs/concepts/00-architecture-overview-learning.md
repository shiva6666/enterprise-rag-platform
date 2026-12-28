# Day 0 + Phase 0 Learnings: Enterprise RAG Architecture & Foundations

> **Scope**: Core Enterprise RAG mental model (Day 0) **plus** everything built and verified in Phase 0 across `pyproject.toml`, `infra/docker`, `migrations`, `docs/adrs`, `packages/contracts`, and `apps/api`.
> **Companion to**: [`11-architecture-overview-learning.md`](11-architecture-overview-learning.md) (Phase 1 vertical slice).
> **Legend**: Items marked **(ext)** are standard industry practice or systems-design reasoning added on top of the architecture docs.
> **Core question**: How does an enterprise turn fragmented, permission-protected knowledge into fast, auditable, grounded, tenant-isolated answers — and what foundations make it *structurally hard* to leak data on Day 1?

---

## 1. The Big Picture: Three Planes & Phase 0 Foundation

A toy RAG app is one script (`load → chunk → embed → query → LLM`). An enterprise platform is **three decoupled planes** with different optimization goals, failure modes, and scaling profiles.

```mermaid
flowchart TB
    subgraph P1["Plane 1: Ingestion (Offline / Async — Throughput &amp; Durability)"]
        ING["Connectors → Parse → Chunk → Embed → Index"]
    end
    subgraph P2["Plane 2: Serving (Online / Sync — Latency p95 &amp; TTFT)"]
        SRV["Auth → ACL Filter → Hybrid Retrieval → Rerank → LLM → SSE"]
    end
    subgraph P3["Plane 3: Governance (Cross-Cutting — Safety &amp; Truth)"]
        GOV["Multi-Tenancy · IdP/SCIM · ACLs · Egress · Injection Defense · Evals · OTel"]
    end

    P3 -. "Fail-closed invariants" .-> P1
    P3 -. "Fail-closed invariants" .-> P2
    ING -. "Derived indices" .-> SRV
```

| Plane | Job | Optimizes for | On failure |
| --- | --- | --- | --- |
| **1. Ingestion** (offline/async) | Pull docs, parse, chunk, embed, index | Throughput, durability | Retry with backoff, then DLQ. Minutes of lag is OK |
| **2. Serving** (online/sync) | Answer a question | Latency (`TTFT p95 < 1.2s`, retrieval `p95 < 350ms`) | Fail fast, degrade gracefully |
| **3. Governance** (cross-cutting) | Tenancy, identity, ACLs, injection defense, evals, tracing | Safety, correctness | Fail **closed** (deny when unsure) |

Plane 3 is not a pipeline stage — it enforces rules across the other two.

**Analogy**: a library with (1) librarians who stock shelves, (2) a help desk that answers questions, and (3) security and quality control over both.

### Phase 0 File Map

| Layer | File | Responsibility |
| --- | --- | --- |
| **Workspace** | `pyproject.toml`, `.python-version`, `uv.lock` | Virtual `uv` workspace root (`package = false`), `ruff`, strict `mypy`, `pytest` |
| **Local Infra** | `infra/docker/docker-compose.yml` | 4-service loopback stack: `postgres` (`pgvector`), `seaweedfs` (S3), `redis`, `otel-collector` |
| **DB Bootstrap** | `infra/docker/postgres/init/01-init-roles.sh` | Extensions (`vector`, `pgcrypto`) + non-superuser roles `rag_admin` and `rag_app` |
| **Migrations** | `migrations/001_phase0_core.sql` | 7 tenant tables, composite tenant PK/FKs, `FORCE RLS`, policies, HNSW + GIN indexes |
| **Migrations** | `migrations/002_phase0_security_propagation.sql` | Triggers syncing `classification_rank` and propagating `acl` from `documents` → `chunks` |
| **Migrations** | `migrations/003_rag_app_least_privilege.sql` | Revokes `INSERT/UPDATE/DELETE` on `tenants` & `UPDATE/DELETE` on `audit_events` from `rag_app` |
| **Migrations** | `migrations/run.sh` | Idempotent migration runner tracking versions in `schema_migrations` |
| **ADRs** | `docs/adrs/0001..0006-*.md` | 6 accepted decisions with explicit revisit triggers |
| **Contracts** | `packages/contracts/src/rag_contracts/tenant.py` | Immutable `TenantContext`, `Classification` ranks (0–3), `effective_principals` |
| **Contracts** | `packages/contracts/src/rag_contracts/ids.py` | Deterministic `make_doc_id`, `make_chunk_id`, `canonicalize_acl`, `compute_acl_hash` |
| **Contracts** | `packages/contracts/src/rag_contracts/envelope.py` | `DocumentStatus`, `MetadataEnvelope`, `ChunkRecord`, `CitationRecord` |
| **Plane 2 Repo** | `apps/api/src/rag_api/__init__.py` | `TenantScopedRepository` (`list`, `get`) + `@contextmanager _tenant_transaction()` |
| **Exit Gate** | `apps/api/tests/test_tenant_repository.py` | Live Postgres RLS isolation, pool hygiene, `WITH CHECK`, least-privilege, trigger propagation |
| **Health Check** | `scripts/phase0_healthcheck.sh` | Verifies Compose, Postgres roles/extensions, migrations, SeaweedFS, Redis, OTel |

### Process & Runtime Entry Points

| Task | Command | Key File / Symbol |
| --- | --- | --- |
| Start local infra | `docker compose --env-file .env -f infra/docker/docker-compose.yml up -d` | `infra/docker/docker-compose.yml` |
| Check infra health | `./scripts/phase0_healthcheck.sh` | `scripts/phase0_healthcheck.sh` |
| Apply DB schema | `bash migrations/run.sh` | `migrations/001..003_*.sql` (runs as `rag_admin`) |
| Run unit + live RLS tests | `set -a && source .env && set +a && uv run pytest -v` | `test_cross_tenant_document_isolation_and_rls_hygiene()` |
| Lint + strict types + lock | `uv run ruff check . && uv run mypy -p rag_contracts -p rag_api -p rag_ingest -p rag_evals && uv lock --check` | `pyproject.toml` |

---

## 2. The Ten Systems Invariants

1. **Five artifacts are never the same thing.** Raw bytes, extracted text, chunk records, vectors, search indices. Only raw docs + metadata DB are the system of record. Indices are disposable.
2. **Identity precedes retrieval.** Resolve user, tenant, groups, clearance before touching any index, cache, or prompt.
3. **Pre-filter, don't post-filter.** Push `tenant_id` + `acl` into both vector and keyword queries.
4. **Defense in depth for ACLs.** Re-check ACLs on the final top-N right before building the prompt.
5. **Deterministic IDs enable idempotency.** `doc_id = hash(source, source_id)`, `chunk_id = doc_id#version#cNNNN`.
6. **Embedding model is coupled to the index.** New model or dimension = new index, then atomic alias swap.
7. **Reranking improves order, never recall.** It can't surface a chunk that retrieval never returned.
8. **Retrieved content is untrusted data, never instructions.**
9. **Citations prove presence, not faithfulness.** `[S1]` only proves the chunk was in the prompt.
10. **Measure retrieval and generation separately.**

---

## 3. Life of a Question (Plane 2 Overview)

1. **Gateway**: verify SSO token, resolve tenant, rate limit.
2. **Query understanding**: rewrite follow-ups using chat history, compile ACL filter.
3. **Hybrid retrieval**: dense (HNSW) and sparse (BM25) in parallel, top 50 each.
4. **RRF fusion**: merge ranked lists, about 40 unique chunks.
5. **Cross-encoder rerank**: pick the top 8.
6. **Context assembly**: ACL re-check, fit token budget (~3.5k), build citation map `[S1..S8]`.
7. **LLM generation**, then citation validation, then SSE stream.

**Worked example**: `Expense-Policy.docx` becomes `doc_8812`, version `v7`, chunk `doc_8812#v7#c0002`. ACL is copied onto every chunk. It is written to four stores: object store, metadata DB, keyword index, vector index. A query for "the previous document" targets `v6`, so old versions stay indexed and are selected by a version predicate.

---

## 4. Data Flow: Phase 0 Tenant Isolation & `FORCE RLS`

```mermaid
sequenceDiagram
    autonumber
    participant Caller as API Route / Test
    participant Ctx as TenantContext (rag_contracts)
    participant Repo as TenantScopedRepository (rag_api)
    participant PG as Postgres (as rag_app: NOBYPASSRLS)

    Caller->>Ctx: Construct from verified identity claims
    Ctx->>Ctx: Validate non-empty tenant_id, user_id, rank 0..3
    Caller->>Repo: list(ctx) / get(ctx, resource_id)
    Repo->>Repo: Runtime check isinstance(ctx, TenantContext)
    Repo->>PG: BEGIN (or SAVEPOINT if nested)
    Repo->>PG: SELECT current_setting('app.current_tenant_id', true)
    Repo->>PG: SELECT set_config('app.current_tenant_id', ctx.tenant_id, true)
    Note over PG: FORCE RLS evaluates:<br/>tenant_id = current_setting('app.current_tenant_id', true)<br/>Unset = NULL → FALSE → 0 rows (fail closed!)
    Repo->>PG: SELECT ... WHERE classification_rank &lt;= $1 AND (acl empty OR acl &amp;&amp; $2)
    PG-->>Repo: Only tenant + ACL + classification-authorized rows
    Repo->>PG: Restore previous_tenant (normal exit only) + COMMIT
    Note over PG: On exception: ROLLBACK reverts SET LOCAL automatically!<br/>No SQL ever runs on an aborted transaction.
```

### Entry Points: Follow Tenant Isolation in Code

| Step | Symbol & Location | What Happens |
| --- | --- | --- |
| 1 | `Classification` / `TenantContext` — `packages/contracts/src/rag_contracts/tenant.py:9,31` | Immutable dataclass validating `tenant_id`, `user_id`, `classification_rank` (0–3), deduping `groups` |
| 2 | `effective_principals` — `packages/contracts/src/rag_contracts/tenant.py:97` | Returns sorted unique `(user_id, *groups)` used for PostgreSQL `acl &&` array overlap |
| 3 | `make_doc_id()` / `make_chunk_id()` — `packages/contracts/src/rag_contracts/ids.py:12,27` | Deterministic SHA-256 `doc_xxx` and version-namespaced `doc_xxx#v7#c0002` |
| 4 | `canonicalize_acl()` / `compute_acl_hash()` — `packages/contracts/src/rag_contracts/ids.py:44,52` | Rejects wildcard `'*'`, sorts/dedupes principals for order-insensitive diffing |
| 5 | `TenantScopedRepository.list()` / `.get()` — `apps/api/src/rag_api/__init__.py:21,47` | Narrow typed reads (no raw `execute(sql)` escape hatch!) |
| 6 | `_tenant_transaction()` — `apps/api/src/rag_api/__init__.py:74` | `@contextmanager` wrapping `connection.transaction()` + `SET LOCAL` |
| 7 | `test_cross_tenant_document_isolation_and_rls_hygiene()` — `apps/api/tests/test_tenant_repository.py:59` | Proves isolation, `TypeError` on missing ctx, pool hygiene, `WITH CHECK`, least-privilege, trigger sync |

---

## 5. Database Architecture, Triggers & Least-Privilege Roles

```mermaid
erDiagram
    TENANTS ||--o{ SOURCES : owns
    TENANTS ||--o{ DOCUMENTS : owns
    TENANTS ||--o{ AUDIT_EVENTS : logs
    SOURCES ||--o{ DOCUMENTS : ingests
    DOCUMENTS ||--o{ DOCUMENT_VERSIONS : tracks
    DOCUMENTS ||--o{ CHUNKS : splits_into
    DOCUMENT_VERSIONS ||--o{ INGESTION_JOBS : schedules
    DOCUMENT_VERSIONS ||--o{ CHUNKS : produces
```

### Schema & Security Entry Points

| Layer | File & Line | Guarantee |
| --- | --- | --- |
| **Role bootstrap** | `infra/docker/postgres/init/01-init-roles.sh` | Creates `rag_admin` (owner) & `rag_app` (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS`) with SQL-safe `format('%I'/'%L')` |
| **Composite tenant keys** | `migrations/001_phase0_core.sql:23,36,80,120` | `PRIMARY KEY (tenant_id, doc_id)` + composite FKs block cross-tenant references even in raw SQL |
| **`FORCE RLS` (all 7 tables)** | `migrations/001_phase0_core.sql:227-233` | Enforces `USING` + `WITH CHECK` policies even against table owner `rag_admin` |
| **Classification trigger** | `migrations/002_phase0_security_propagation.sql:17` | `BEFORE INSERT OR UPDATE` auto-derives `classification_rank` (0..3) from `classification` |
| **Chunk security trigger** | `migrations/002_phase0_security_propagation.sql:44` | `BEFORE INSERT OR UPDATE` overwrites `chunks.acl` + `classification_rank` from parent `documents` |
| **ACL propagation trigger** | `migrations/002_phase0_security_propagation.sql:64` | `AFTER UPDATE` copies parent ACL/classification edits down to all existing child `chunks` |
| **Least-privilege revokes** | `migrations/003_rag_app_least_privilege.sql:6-10` | `rag_app` has `SELECT`-only on `tenants` and `SELECT, INSERT`-only on `audit_events` |

### RLS Policy Evaluation Truth Table

| Role | `app.current_tenant_id` | Query Result (`SELECT`) | Cross-Tenant `INSERT` |
| --- | --- | --- | --- |
| `postgres` (superuser) | unset | **ALL tenants** (bypasses `FORCE RLS`!) | Allowed (NEVER use in app!) |
| `rag_admin` (owner) | unset | **0 rows** (blocked by `FORCE RLS`!) | `InsufficientPrivilege` |
| `rag_admin` (owner) | `'t_acme'` | Only `t_acme` rows | Only `t_acme` rows |
| `rag_app` (runtime) | unset | **0 rows** (fail closed!) | `InsufficientPrivilege` |
| `rag_app` (runtime) | `'t_acme'` | Only `t_acme` rows | `InsufficientPrivilege` for `t_globex` (`WITH CHECK`) |

---

## 6. Debugging a Bad Answer (Walk in Order)

| # | Question | If "no" |
| --- | --- | --- |
| 1 | Is the right doc indexed and fresh? | Ingestion/sync failure (DLQ, cursor, parser/OCR, version swap) |
| 2 | Did tenant + ACL filter allow it? | Correct denial, or stale ACL sync |
| 3 | In dense or sparse top-K? | **Recall failure** (chunking, query rewrite, BM25 analyzers, embedding model) |
| 4 | Survived RRF + rerank? | **Ranking failure** (RRF k/weights, reranker, dedupe) |
| 5 | Fit in the token budget? | Context assembly failure |
| all yes | Answer still wrong | Generation/grounding failure (prompt, model, validator) |

---

## 7. Glossary

| Term | Meaning |
| --- | --- |
| **ACL** | Per-document list of authorized principals, inherited from source, denormalized onto every chunk |
| **ANN** | Approximate Nearest Neighbor: sub-linear vector search trading tiny recall for big speed (HNSW, IVF) |
| **Bi-encoder** | Embeds query and doc separately. Fast, indexable, less precise |
| **Cross-encoder** | Reads (query, doc) together. Slow, unindexable, most precise. Used for rerank |
| **BM25** | Lexical ranking: term frequency (saturating) + IDF + length normalization |
| **RRF** | Rank-only fusion: `Σ 1/(k + rank_i(d))`. No score normalization needed |
| **Faithfulness** | Every claim in the answer is supported by retrieved evidence |
| **HyDE** | Embed an LLM-drafted fake answer to find answer-like chunks. Adds latency, so keep only if evals improve |
| **Metadata envelope** | Header carried through every stage: `doc_id`, `version`, `source_ref`, `content_hash`, `tenant_id`, `acl`, `classification` |
| **Parent-child retrieval** | Match on small child chunks (~150 tok), send the larger parent (600–1000 tok) to the LLM |
| **Pre-filtering** | Apply tenant/ACL predicates inside index traversal, before collecting top-K |
| **TTFT** | Time To First Token, the main perceived-latency metric |
| **DLQ** | Dead-letter queue for jobs that exhausted retries |
| **p95** | 95% of requests are faster than this value |
| **SCIM** | Protocol that syncs users/groups from the IdP so revocations propagate |
| **RBAC / ABAC** | Role-based / attribute-based access control |
| **SSE** | Server-Sent Events: one-way streaming of tokens over HTTP |

---

## 8. Ingestion Deep Dive (ext)

**Four stores, no shared transaction.** One document fans out to object store, metadata DB, keyword index, vector index. Track state in the metadata DB:

```text
PENDING → PARSED → CHUNKED → EMBEDDED → INDEXED   (+ FAILED / SUPERSEDED / TOMBSTONED)
```

- **Write order**: object store, then metadata DB, then indices. Indices are derived, so a crash leaves a doc that isn't `INDEXED` yet and a retry or reconciler finishes it.
- **Deletes need tombstones.** Use source delta APIs (Graph delta tokens, Drive `changes.list`) that report deletions. Otherwise deleted docs stay searchable (a compliance bug).
- **Chunk-level diffing**: hash each chunk's text and reuse the stored embedding if unchanged. This is the biggest embedding-cost saver.
- **Pipeline**: parse, OCR, normalize (Unicode NFC), chunk, embed.

**Chunking guidance**

| Strategy | Pros | Cons |
| --- | --- | --- |
| Fixed tokens + overlap | Trivial | Cuts mid-sentence and mid-table |
| Structure-aware (headings, then paragraphs) | Coherent chunks | Needs good parsing |
| Semantic (split on similarity drop) | Topical coherence | Extra cost, tuning-sensitive |

- Count tokens with the **embedding model's tokenizer**.
- **Prepend the heading path** to embedded text (`"Expense Policy > §2.1 Hotel Limits\n..."`).
- Treat tables as atomic units. Never split a row.
- With parent-child, **dedupe by `parent_id`** after retrieval so one parent doesn't eat several slots.

---

## 9. Retrieval Deep Dive (ext)

**Embeddings**
- L2-normalized vectors make cosine equal to dot product (cheapest op).
- Many models are asymmetric (different prefix for query vs document). Using the wrong one silently hurts recall.

**Memory math (1M chunks × 1024 dims)**

| Representation | Size |
| --- | --- |
| `float32` | ~4.1 GB |
| `int8` quantized | ~1 GB |
| binary | ~128 MB (needs rescoring with full vectors) |

**HNSW knobs**: `M` (links per node), `efConstruction` (build quality), `efSearch` (runtime recall-vs-latency dial, tune against the golden set).

**Filtered HNSW is hard.** The graph is built over all vectors. A restrictive filter makes traversal reject most nodes, so recall drops or latency spikes. Mitigations: exact scan when filter cardinality is small, filter-aware graph/traversal (Qdrant, ACORN, `pgvector` iterative scan), or **partition per tenant**.

**BM25**
```text
score(q,d) = Σ_t IDF(t) · f(t,d)(k1+1) / ( f(t,d) + k1(1 − b + b|d|/avgdl) )
```
`k1` ≈ 1.2–2.0 (saturation), `b` ≈ 0.75 (length normalization). In a shared multi-tenant index, IDF and `avgdl` are polluted by other tenants' corpora.

**RRF (`k = 60`)**
```python
def rrf(rankings, k=60):
    scores = defaultdict(float)
    for ranking in rankings:
        for rank, cid in enumerate(ranking, 1):
            scores[cid] += 1.0 / (k + rank)
    return sorted(scores, key=scores.get, reverse=True)
```
Small `k` rewards top-1 heavily. Large `k` flattens it so agreement between lists matters more. Weighted RRF is possible. Tune against `Recall@K`.

**The funnel**: 50 dense + 50 sparse → ~40 fused → 8 reranked. A recall miss upstream can't be fixed by the reranker.

**Latency budget (illustrative)**

| Stage | ~p95 |
| --- | --- |
| Auth + ACL compile (cached) | 10–20 ms |
| Query embedding | 20–40 ms |
| Dense and sparse (parallel, so max not sum) | 40–80 ms |
| Fusion | < 5 ms |
| Rerank (40 pairs, GPU) | 80–150 ms |
| ACL re-check (DB) | 5–15 ms |

An LLM query-rewrite alone costs 150–300 ms, so rewrite only when there is chat history, use a small model, or skip for self-contained questions.

**Serving path skeleton**
```python
async def answer(req, principal):
    scope = compile_scope(principal)
    q = await maybe_rewrite(req.question, req.history)
    qv = await embed_query(q, model=live_index.embed_model)
    dense, sparse = await asyncio.gather(
        vector_search(qv, k=50, scope=scope),
        keyword_search(q, k=50, scope=scope),
    )
    fused = rrf([ids(dense), ids(sparse)])[:40]
    top8 = (await rerank(q, fused))[:8]
    allowed = await meta_db.authorize(top8, principal)
    ctx = pack_context(allowed, token_budget=3500)
    return stream_llm(q, req.history, ctx)
```

---

## 10. Security Deep Dive (ext)

- **Pre-filter vs post-filter**: post-filtering can leave 3 results out of 50 and can leak that a document exists (counts, timing).
- **Filter explosion**: a user in 400 groups means a 400-term filter on every query. Fix with **ACL set IDs**: dedupe ACLs, store `acl_set_id` on chunks, cache the user's allowed set IDs.
- **Second ACL check reads the metadata DB, not the index.** The index copy can lag. The DB is authoritative.
- **Cache keys must include identity**: `(tenant_id, hash(principals), normalized query, index_version)`. A query-only key is a cross-user leak.
- **Prompt injection**
  - Wrap evidence in delimiters and instruct the model that it is data only.
  - **Escape delimiter sequences** inside chunk text (a doc can contain `</evidence>` plus fake instructions).
  - **Egress controls**: even a hijacked model shouldn't be able to exfiltrate (no arbitrary outbound calls).
- **Fail closed** on missing or ambiguous auth.

**Multi-tenancy models**

| Model | Isolation | Cost | Notes |
| --- | --- | --- | --- |
| Pooled (shared index + filter) | Logical only | Lowest | Filtered-HNSW issue, noisy neighbors, shared BM25 stats |
| Bridge (index per tenant) | Strong | Medium | Per-tenant tuning/deletion, many indices to run |
| Silo (cluster/account per tenant) | Strongest | Highest | BYOK, data residency, regulated customers |

Per-tenant deletion (GDPR, termination) is a trivial drop in bridge/silo and painful in pooled.

---

## 11. Generation, Migration, Evals & Observability (ext)

- **Generation & validation**: pack strongest evidence first (models attend best to start/end). Label `[S1..S8]`, map back to `chunk_id` in code. Check `[S#]` inline/cheap; run claim-level faithfulness checks (NLI/LLM judge) async or in CI.
- **Embedding model migration (blue/green alias swap)**:
  1. Create new index (`chunks_emb_v4`) with new dimension and metric.
  2. Dual-write new/changed chunks; backfill from stored chunk text (no re-parse!).
  3. Compare `Recall@K` / `nDCG` on the golden set.
  4. Atomically repoint the alias (query path asserts model ID matches).
  5. Keep old index for rollback, drop later.
- **Evals & observability**: Retrieval (`Recall@K`, `MRR`, `nDCG`), Generation (faithfulness, answer relevance, citation precision/recall). Label golden sets at **document + section/span** level (not brittle `chunk_id`s). One OTel `trace_id` per query — **never log chunk text**. Track freshness SLO (*"95% of source changes searchable within N minutes"*).

---

## 12. Document Versioning & Concurrent Updates (ext)

### 12.1 The Problem
Several versions of one document can be in flight at once. Two core rules:
- **Writing is not visibility.** Jobs write `#vN#` chunks freely; only chunks of `current_version` are visible.
- **One atomic, guarded commit decides what is live.**

### 12.2 The Bug: Out-of-Order Completion
```text
t0  v1 job starts
t1  v2 arrives, v2 job starts
t2  v2 finishes first → marked current
t3  v1 finishes late  → marked current   <-- stale data wins, NO error!
```

### 12.3 The Fix: Guarded Commit (Compare-And-Set)
```sql
UPDATE documents
SET    current_version = :v, status = 'INDEXED'
WHERE  doc_id = :doc_id
  AND  current_version < :v      -- never go backwards
  AND  target_version  = :v;     -- only if I'm still the intended version
-- rows_affected = 0 → superseded; discard work, schedule cleanup
```
Use the source's version if strictly ordered, otherwise assign your own **monotonic ingest sequence** (restores/rollbacks can make source versions go backwards).

### 12.4 Scenario: v1 Live, v2 Processing, v3 Arrives
**Decision: supersede v2, don't finish it. v1 stays live throughout.**
1. **Record intent first**: `UPDATE documents SET target_version = 3 WHERE doc_id = :id AND target_version < 3`.
2. **Cancel v2 as best effort** (optimization, not guarantee):

| Layer | What it does | Can it fail? |
| --- | --- | --- |
| Cooperative cancel | v2 checks `target_version` at stage boundaries and exits early | Yes (only between stages) |
| Queue coalescing | Per-doc ordering (Kafka key = `doc_id`, SQS FIFO group, Temporal ID) drops older queued work | Yes (doesn't stop a running job) |
| **Guarded commit (fencing)** | Final flip only succeeds if still newest | **No — this is the safety net** |

3. **Defend against zombie workers**: fencing token (version + attempt), leases/heartbeats, idempotent writes to invisible `#v2#` keys.
4. **Coalesce bursts** (`v3, v4, v5` → index only latest) and **reuse work** via chunk `content_hash`.

### 12.5 Timeline
```text
t0  v1 live          current=1  target=1
t1  v2 arrives       current=1  target=2   v2 job starts
t2  v3 arrives       current=1  target=3   v2 told to cancel, v3 starts
t3  v2 hits a stage boundary → sees target=3 → exits, SUPERSEDED
t4  v3 finishes      CAS passes → current=3   (v3 live)
t5  zombie v2 tries to commit → target≠2 → rejected
t6  GC removes v2 chunks (and v1 after retention)
```

```mermaid
flowchart TB
    A["v1 job (slow)"] --> G
    B["v2 job (fast)"] --> G
    G{"Gate: is my version newer<br/>than current AND target?"}
    G -- yes --> L["Goes live"]
    G -- no --> D["Discarded, cleaned up later"]
```

### 12.6 Edge Cases
- **v3 fails permanently**: keep `v1` live, flag doc, DLQ + alert, retry. Don't silently fall back to `v2`.
- **v2 commits just as v3 arrives**: CAS decides (`current_version < :v` → `v3` still beats `v2`).
- **Delete mid-flight**: model as version `N+1` with a tombstone.
- **ACL change mid-flight**: track `acl_version` separately and re-read ACL at commit time.
- **Same content, new version**: `content_hash` unchanged → skip re-embedding, bump pointer only.

### 12.7 Cleanup Job (Cron / Background GC)
| Problem | Fixed by cron? |
| --- | --- |
| Leftover chunks wasting space | Yes |
| Users seeing stale data right now | No (needs version filter + guard) |
| Late v2 overwriting v3 as current | No (needs guarded commit) |

- **Query-time `version = current_version` + guarded commit**: stale data is never *shown*.
- **Background GC (idempotent, 24h grace period)**: stale data is eventually *deleted* (and stuck jobs reaped).

---

## 13. Real-World Gotchas Caught While Building Phase 0

1. **Superusers bypass even `FORCE ROW LEVEL SECURITY`.** Split `rag_admin` (schema owner) from `rag_app` (`NOSUPERUSER`, `NOBYPASSRLS`) in `01-init-roles.sh`, quoting dynamic identifiers/passwords with `format('%I'/'%L')` + `\gexec`.
2. **`FORCE RLS` blocked `rag_admin` itself during test seeding**: `InsufficientPrivilege: new row violates row-level security policy for table "tenants"`. Fix: scope `app.current_tenant_id` per tenant even for admin seed/cleanup transactions.
3. **Default privileges are too broad (`003_rag_app_least_privilege.sql`)**: `ALTER DEFAULT PRIVILEGES ... GRANT SELECT, INSERT, UPDATE, DELETE` silently gave `rag_app` mutation access to `tenants` and `audit_events`. Explicitly `REVOKE` so runtime code can never flip `allow_external_llm` or delete audit rows.
4. **MinIO → SeaweedFS (`chrislusf/seaweedfs:4.59`)**: MinIO stopped publishing free pre-built public Docker Hub images; single-node SeaweedFS `-s3` is a clean persistent drop-in.
5. **Distroless `otel-collector-contrib`**: no `sh`/`wget`/`curl` inside — expose `:13133` and check externally instead of adding a broken container healthcheck.
6. **Port collisions & LAN safety**: bind dev ports to `127.0.0.1` and parameterize `REDIS_PORT` in `.env` (`6379` collided immediately with an existing host Redis). Pass `REDISCLI_AUTH` in env and use `--maxmemory-policy noeviction`.
7. **Exception silencing (`ruff B012`) & aborted transactions**: original `_TenantTransaction.__exit__` had `return self._transaction.__exit__(...)` inside `finally:` (silenced exceptions!) AND ran `set_config(...)` unconditionally after errors (`InFailedSqlTransaction`). Replaced with `@contextmanager` wrapping `with conn.transaction():`.
8. **`mypy --strict` catches**: missing return errors from `-> bool` `__exit__`, unguarded `fetchone()[0]`, and `bool | None` mismatch.

### Phase 0 Decisions Locked in ADRs (`docs/adrs/`)

| ADR | Choice Locked | Primary Revisit Trigger |
| --- | --- | --- |
| **0001** | Postgres 16 (`pgvector 0.8.5` + `tsvector`) + SeaweedFS S3 | `>5–10M` chunks, `p95 > 80ms`, or BM25 recall gap |
| **0002** | Shared index + `TenantContext` + `FORCE RLS` (`rag_app`) | Regulated tenant needing CMK/VPC or filtered-ANN drop |
| **0003** | RRF (`k = 60`) hybrid fusion default | Weighted/DBSF beats RRF by `≥ +3% NDCG@10` |
| **0004** | Structure-aware chunking (`300–450` tok, ~10% overlap, prefix) | Any doc category scores `< 0.80 Recall@20` |
| **0005** | `1024`-dim L2-normalized cosine + blue/green alias swap | Alt model/dim yields `≥ +3%` eval lift justifying RAM & re-index |
| **0006** | Deny-by-default LLM/embedding gateway (`allow_external_llm = false`) | New region/provider/sub-processor or air-gapped deployment |

---

## 14. Design Trade-Offs ("Why This, Not That?")

In Staff interviews, **naming the alternative you rejected and its trigger to switch** matters more than naming the tool you picked.

| Decision | What We Chose (Phase 0) | Alternative Rejected | Why Rejected Now | Trigger to Switch |
| --- | --- | --- | --- | --- |
| **Tenant isolation** | Pooled shared tables + `TenantContext` + `FORCE RLS` | Dedicated DB/cluster per tenant (Silo) | Massive cost & migration sprawl before product-market fit | Regulated tenant requiring BYOK/CMK, data residency, or contractual physical isolation |
| **DB role model** | `rag_admin` (owner) + `rag_app` (`NOBYPASSRLS`) | Single `postgres` superuser | Superusers silently bypass `FORCE RLS` — makes RLS theater | — |
| **Tenant binding** | `set_config('app.current_tenant_id', $1, true)` (`SET LOCAL`) | Session-level `SET` | Leaks Tenant A into Tenant B's pooled connection on crash/early return | — |
| **ACL propagation** | Postgres triggers (`002_phase0_security_propagation.sql`) | Trust every app/worker write path to update `chunks` | Guaranteed drift the moment a second writer or backfill script ships | Moving chunks out of Postgres → dual-write + reconciliation loop |
| **Monorepo shape** | Virtual `uv` root (`package = false`) + pure `rag-contracts` | Single flat `src/` package | Mixes heavy OCR/ML deps with low-latency serving API; blocks independent deploys | — |
| **Vector/FTS baseline** | Postgres `pgvector` + `tsvector` + SeaweedFS | Qdrant + OpenSearch + Kafka on Day 1 | Weeks of infra ops before proving tenancy or retrieval quality | `>5–10M` chunks, `p95 > 80ms`, or BM25 recall gap in evals |
| **Repo API surface** | Narrow typed `list()` / `get()` requiring `TenantContext` | Generic `repo.execute(sql)` | Escape hatch bypasses ACL/classification filters silently | — |

---

## 15. Staff Level QA

### Q1. "You turned on PostgreSQL Row-Level Security, yet your app still leaked another tenant's rows. Why?"
- **Naive answer**: *"Maybe my `CREATE POLICY` syntax was wrong."*
- **Staff answer**: *"Two classic causes: (1) Connecting as a **`SUPERUSER` or `BYPASSRLS` role** (like Docker's default `postgres`), which silently bypasses even `FORCE ROW LEVEL SECURITY`. Fix: run app traffic strictly as a dedicated `NOSUPERUSER NOBYPASSRLS` role (`rag_app`). (2) Leaving a table owner without `FORCE ROW LEVEL SECURITY`, or using session-level `SET` instead of transaction-local `SET LOCAL` on a pooled connection so Tenant A's setting bleeds into Tenant B's next request."*

### Q2. "Why `set_config(..., true)` instead of `SET app.current_tenant_id = ...`?"
- **Naive answer**: *"Just remember to run `RESET` in a `finally` block."*
- **Staff answer**: *"If the process dies, the socket drops, or a query errors into Postgres's aborted transaction state (`InFailedSqlTransaction`), your `finally` cleanup fails or never runs — leaving Tenant A pinned on the pooled connection. `set_config(..., true)` is **transaction-local (`SET LOCAL`)**: Postgres itself automatically clears or reverts it on `COMMIT`, `ROLLBACK`, or savepoint abort."*

### Q3. "If you already have RLS on `chunks`, why put `tenant_id` in primary keys and foreign keys too?"
- **Naive answer**: *"Belt and suspenders — just feels safer."*
- **Staff answer**: *"Composite keys `(tenant_id, doc_id)` give three concrete wins: (1) **Referential integrity across tenants** — a chunk in `t_acme` cannot reference a `document` row in `t_globex` even under `rag_admin`; (2) **Natural partition/shard key** if you later shard or migrate to Citus/per-tenant tables; (3) **Index locality** — B-tree indexes led by `tenant_id` keep tenant scans tight."*

### Q4. "Why enforce chunk `acl` and `classification_rank` via Postgres triggers instead of in Python?"
- **Naive answer**: *"Triggers are faster."*
- **Staff answer**: *"Actually triggers add tiny write overhead — we accept it for **single-source-of-truth integrity**. In enterprise RAG, ACLs get touched by uploads, connectors, admin consoles, backfills, and migration scripts. Putting `BEFORE INSERT/UPDATE` and `AFTER UPDATE` triggers in `002_phase0_security_propagation.sql` guarantees a buggy worker **cannot** write a stale or forged ACL onto a chunk, and updating a document's ACL propagates to every chunk inside the exact same ACID transaction."*

### Q5. "Why did you revoke `UPDATE` and `DELETE` on `audit_events` from `rag_app`?"
- **Naive answer**: *"Because the app doesn't need to delete logs."*
- **Staff answer**: *"Blast-radius containment for compliance (SOC 2 / ISO 27001). Even if the API tier is compromised via RCE or SQL injection, `rag_app` **cannot** flip `tenants.allow_external_llm = true` to exfiltrate data or erase `audit_events` to cover tracks. Default Postgres privileges often grant broad DML silently — explicit `REVOKE` in migrations closes that gap."*

### Q6. "Two workers process `v1` and `v2` of the same doc concurrently. `v2` finishes first, then slow `v1` finishes. How do you guarantee `v1` never becomes live?"
- **Naive answer**: *"Run a nightly cron job to clean up old versions."*
- **Staff answer**: *"Cron only reclaims disk later — worse, if `v1` already overwrote `current_version`, cron treats `v1` as truth and **deletes `v2` permanently**! The fix is **writing ≠ visibility** plus a **guarded CAS commit**: write versioned chunk IDs (`#v1#`, `#v2#`) invisibly, then flip `current_version` with `WHERE current_version < :v AND target_version = :v`. Late `v1` gets `0 rows affected` and is discarded; cron GC only deletes unreferenced chunks after a grace period."*

### Q7. "How do you prevent a wildcard sharing link (`'anyone'`) from leaking across tenants?"
- **Naive answer**: *"Store `acl = ['*']` for public docs."*
- **Staff answer**: *"We explicitly forbid `'*'` in `canonicalize_acl()` (`ValueError`). Organization-wide docs use a **tenant-scoped virtual group** like `grp:tenant:t_acme:all`. Even if a filter bug happened, `grp:tenant:t_acme:all` never matches a principal from `t_globex`."*

### Q8. "Why put `return` inside `finally:` in Python's `__exit__` — isn't it harmless?"
- **Naive answer**: *"It guarantees cleanup runs and returns the transaction status."*
- **Staff answer**: *"It's a notorious bug (`ruff B012`). A `return` inside `finally:` **silently discards any exception** raised inside `try:` or `except:` — hiding failed `set_config` resets or DB errors with zero traceback. Use `@contextmanager` over `with connection.transaction():` so exceptions propagate intact and Postgres rollback automatically cleans up `SET LOCAL`."*

### Q9. "Why separate `rag-contracts`, `rag-api`, and `rag-ingest` in a monorepo before writing a single feature?"
- **Naive answer**: *"It looks cleaner."*
- **Staff answer**: *"Plane 1 (ingestion) pulls in heavy memory/CPU/ML deps (OCR, Docling, `pypdf`, `python-docx`, embedding batches) and scales on **queue depth**. Plane 2 (serving) must stay lean and cold-start fast, scaling on **p95 latency/TTFT**. Keeping a virtual `uv` workspace root (`package = false`) and a zero-dependency `rag-contracts` package prevents accidental cross-plane imports from Day 1 while keeping one lockfile and unified CI checks."*

### Q10. "If you run RAG on Postgres with `pgvector` and `tsvector`, when do you actually leave Postgres?"
- **Naive answer**: *"As soon as we go to production — Postgres isn't a real vector DB."*
- **Staff answer**: *"Postgres + `pgvector 0.8` easily handles low millions of chunks with ACID writes and RLS. We don't guess — our ADRs record **measurable revisit triggers**: peel keyword search → **OpenSearch** when exact-code `Recall@20` lags or multi-language BM25 analyzers are needed; peel vectors → **Qdrant/Milvus/OpenSearch** when corpus exceeds **5–10M chunks**, filtered-ANN `p95 > 80ms`, or bulk re-index contention impacts serving p95."*

### Q11. "Why put `FORCE ROW LEVEL SECURITY` on the `tenants` table too — didn't that break your own `rag_admin` test seeding?"
- **Naive answer**: *"Good catch, remove RLS from `tenants` so seeding is easier."*
- **Staff answer**: *"That failure (`new row violates row-level security policy for table "tenants"`) **proved** our guardrail works. Leaving `tenants` unprotected lets a compromised query enumerate every customer name, `data_region`, and `allow_external_llm` flag — leaking metadata about who your customers are. Keeping `FORCE RLS` on `tenants` simply forces `rag_admin` to scope `app.current_tenant_id` explicitly inside a transaction per tenant during onboarding or test setup."*

### Q12. "Why ban a generic `repository.execute(sql)` helper in Phase 0?"
- **Naive answer**: *"A generic helper avoids boilerplate methods."*
- **Staff answer**: *"It destroys your compile-time safety boundary. One convenient `repo.execute("SELECT ...")` call lets any future developer bypass `classification_rank` and `acl && principals` checks without a code-review red flag. Narrow, typed methods (`list(ctx)`, `get(ctx, resource_id)`) make the **secure path the only path**."*

### Q13. "Why set Redis to `--maxmemory-policy noeviction` and pass `REDISCLI_AUTH` in env?"
- **Naive answer**: *"Use `allkeys-lru` and `redis-cli -a $PASSWORD`."*
- **Staff answer**: *"`allkeys-lru` is great for pure caches, **catastrophic for queues**: under memory pressure Redis silently drops queued ingestion jobs with zero alert, leaving docs permanently unindexed. `noeviction` fails loudly on write so backpressure triggers alerts. Passing `REDISCLI_AUTH` via env prevents credentials from appearing in `ps aux` or container inspect args."*

### Q14. "Why write `migrations/run.sh` with `schema_migrations` instead of running `CREATE TABLE IF NOT EXISTS` at API startup?"
- **Naive answer**: *"App-startup DDL means zero deploy steps."*
- **Staff answer**: *"Three failures in prod: (1) Multiple API pods race on startup DDL; (2) Runtime **`rag_app` must never hold DDL rights** (violates least privilege); (3) Failed half-applied migrations leave replicas in unknown states. Separate `rag_admin` migrations wrapped in `BEGIN`/`COMMIT` + tracked in `schema_migrations` keep deploys atomic, repeatable, and auditable."*

### Q15. "MinIO stopped publishing free Docker Hub images right before you started. How did you handle that without rewriting your codebase?"
- **Naive answer**: *"Use local filesystem paths in dev and S3 in prod."*
- **Staff answer**: *"Local disk vs S3 creates dev/prod drift (permissions, path-style URLs, `Content-Type`, bucket creation, streaming). Because we kept object storage behind an **`ObjectStore` Protocol**, swapping MinIO → single-node **SeaweedFS (`4.59 -s3`)** took zero application code changes — just one Compose service swap. Same pattern protects us if we later swap `pgvector` → Qdrant or `tsvector` → OpenSearch."*

### Q16. "Why write 6 ADRs *with revisit triggers* in Phase 0 instead of just picking tools?"
- **Naive answer**: *"ADRs are documentation overhead nobody reads."*
- **Staff answer**: *"ADRs stop **recurring architecture debates and premature optimization**. Every Phase 0 choice records *why* we picked the boring baseline now and the **exact metric** that triggers upgrading (`>5–10M chunks`, `p95 > 80ms`, `≥ +3% NDCG@10`, `< 0.80 Recall@20`, regulated CMK contract). Six months later, nobody argues on vibes — you check the metric against the trigger."*

---

## 16. Active Recall Drill (Answer Out Loud Before Expanding)

<details>
<summary>1. Name the 3 planes and what each optimizes for — and fails toward.</summary>

- **Ingestion** (offline/async): throughput & durability → retry + DLQ (minutes of lag OK).
- **Serving** (online/sync): latency (`TTFT p95 < 1.2s`, retrieval `p95 < 350ms`) → fail fast & degrade gracefully.
- **Governance** (cross-cutting): safety & correctness → fail **closed** (deny when unsure).
</details>

<details>
<summary>2. What are the 2 ways PostgreSQL RLS silently fails in production?</summary>

1. Connecting as a `SUPERUSER` or `BYPASSRLS` role (bypasses even `FORCE ROW LEVEL SECURITY`).
2. Using session-level `SET` instead of transaction-local `SET LOCAL` (`set_config(..., true)`) on pooled connections, bleeding Tenant A into Tenant B's next request.
</details>

<details>
<summary>3. Why can a nightly cleanup cron NEVER replace a guarded CAS commit?</summary>

Cron only deletes stale chunks later. Without `WHERE current_version < :v AND target_version = :v`, a late `v1` can mark itself current after `v2` — and cron will then treat `v1` as truth and **permanently delete `v2`**.
</details>

<details>
<summary>4. Which 2 tables lost write privileges for `rag_app` in migration `003`, and why?</summary>

- `tenants`: revoked `INSERT, UPDATE, DELETE` (`rag_app` can never flip `allow_external_llm`).
- `audit_events`: revoked `UPDATE, DELETE` (`rag_app` can append logs, never erase history).
</details>

<details>
<summary>5. Why is `return` inside `finally:` dangerous in a Postgres transaction wrapper?</summary>

Python's `return` in `finally:` silently swallows any exception raised in `try:`/`except:` (`ruff B012`), hiding failed cleanup or DB errors. On top of that, running `set_config(...)` after a query error fails with `InFailedSqlTransaction`.
</details>

---

## 17. Known Phase 0 Simplifications (What Interviewers Will Probe)

Saying *"here's what I intentionally deferred and why"* reads as strong Staff judgment:

| Gap in Phase 0 Code | Impact Right Now | Production Fix (Phase / Trigger) |
| --- | --- | --- |
| `001_phase0_core.sql` lacks `current_version_seq`, `target_version_seq`, `acl_version` | Concurrent `v1`/`v2`/`v3` CAS guard isn't active in SQL yet | Add `migrations/004_version_cas.sql` before automated connectors (Phase 3) |
| `migrations/run.sh` checks applied version names only | Won't detect an edited already-applied `.sql` file or concurrent deploy race | Add SHA-256 checksum column + `pg_advisory_lock` |
| `TenantScopedRepository` opens/takes a single sync `psycopg.Connection` | No pool sizing, timeouts, or statement timeouts yet | `psycopg_pool.ConnectionPool` + `statement_timeout` (Phase 2/6) |
| `ingestion_jobs` has no `lease_expires_at` / heartbeat column yet | Crashed `RUNNING` workers require manual recovery | Add `lease_expires_at` + reaper sweep (Phase 3) |

---

## 18. Hands-On "Break It On Purpose" Lab

Run these 5 checks against your local stack to cement every Phase 0 invariant:

1. **Prove `rag_app` fails closed with no tenant scope**:
   ```bash
   set -a && source .env && set +a
   psql "$DATABASE_URL_APP" -c "SELECT doc_id FROM documents;"
   # Expected: 0 rows (NOT an error, NOT all tenants!)
   ```
2. **Prove `FORCE RLS` bites even `rag_admin`**:
   ```bash
   psql "$DATABASE_URL_ADMIN" -c "INSERT INTO tenants (tenant_id, display_name) VALUES ('t_oops', 'Oops');"
   # Expected: ERROR: new row violates row-level security policy for table "tenants"
   ```
3. **Prove `rag_app` cannot tamper with tenant egress or audit history**:
   ```bash
   psql "$DATABASE_URL_APP" -c "UPDATE tenants SET allow_external_llm = true;"
   psql "$DATABASE_URL_APP" -c "DELETE FROM audit_events;"
   # Expected: ERROR: permission denied for table ...
   ```
4. **Prove wildcard `'*'` ACL is rejected**:
   ```bash
   uv run python -c "from rag_contracts import canonicalize_acl; canonicalize_acl(['grp:eng', '*'])"
   # Expected: ValueError: Wildcard '*' ACL is forbidden
   ```
5. **Prove `TenantContext` cannot be mutated or omitted**:
   ```bash
   uv run pytest apps/api/tests/test_tenant_repository.py packages/contracts/tests/ -v
   ```

---

## 19. Your 60-Second System Design Whiteboard Pitch

When an interviewer asks *"How do you architect multi-tenant foundations for an Enterprise RAG platform before adding AI?"*, draw this and narrate in **60 seconds**:

```text
  [Plane 1: Ingestion]        [Plane 3: Governance — fail closed]        [Plane 2: Serving]
  (throughput · DLQ)    ──▶   TenantContext · Least-Privilege Roles  ◀── (latency · TTFT)
                               FORCE RLS · DB Triggers · ADRs
                                             │
                       ┌─────────────────────┴─────────────────────┐
                       ▼                                           ▼
           [Postgres 16 + pgvector]                     [SeaweedFS / S3 Store]
           (SOR + composite tenant keys                 (raw docs + parsed.json
            + CAS version guards + audit)                — rebuildable indices!)
```

> *"Before writing prompts or picking a managed vector DB, I lock down three decoupled planes — Ingestion for throughput, Serving for latency, and Governance failing closed across both — inside a virtual `uv` workspace where `rag-contracts` is pure stdlib so planes never import each other. The database separates `rag_admin` (owner/migrations) from `rag_app` (`NOSUPERUSER`, `NOBYPASSRLS`) because superusers silently bypass `FORCE RLS`. Every tenant table carries composite `(tenant_id, ...)` keys, `FORCE RLS` policies with `WITH CHECK`, and `SET LOCAL` transaction-scoped binding so pooled connections can never bleed across tenants — unscoped queries return zero rows. Triggers keep chunk `acl` and `classification_rank` authoritative from parent documents, and explicit `REVOKE`s prevent the runtime role from mutating tenant egress flags or deleting audit rows. Finally, concurrent updates follow 'writing is not visibility': deterministic `#vN#` keys, monotonic `target_version` intent, and a guarded CAS commit so late jobs never overwrite newer data — while cron GC deletes stale chunks later."*

---

## 20. One-Liners to Remember

- Three planes: stock the shelves, answer questions, guard the building.
- `FORCE RLS` means nothing if your app connects as a superuser — isolate `rag_admin` vs `rag_app`.
- Always scope pooled connections with `SET LOCAL` (`set_config(..., true)`), never session `SET`.
- Revoke what default privileges silently grant (`tenants` mutations, `audit_events` deletes).
- Put ACL/classification invariants in DB triggers, not just developer discipline.
- Never `return` in `finally:`, and never run cleanup SQL on an aborted transaction.
- Unscoped query = `0` rows (fail closed), never *"oops, all tenants."*
- Filter by permission **during** search, not after.
- The reranker can only reorder what retrieval found.
- A citation proves presence, not truth.
- Measure finding and answering separately.
- Writing is not visibility: **write freely, commit once, guarded.**
- Record the latest version first, cancel if you can, always guard the final step.
- Cron deletes stale data later. The guard keeps it from being shown now.

## 21. Open Questions Leading Into Phase 1 & Beyond

- **Phase 1 (built — see [`11-architecture-overview-learning.md`](11-architecture-overview-learning.md))**: upload validation, parsing, chunking, embeddings, `hnsw.iterative_scan`, citation validation, egress gate, and Next.js SSE UI.
- **Chunk sizing & overlap**: measure per document type against a golden dataset.
- **RRF tuning**: tuning `k` and weighted fusion against `Recall@K` and `NDCG@10`.
- **Pooled → Bridge/Silo trigger**: deciding which enterprise tenants justify per-tenant indices or clusters.
- **ACL compaction**: `acl_set_id` hashing when users belong to 400+ nested groups.
- **Full CAS job runner**: adding `current_version_seq` / `target_version_seq` / `acl_version` + lease sweeping to `ingestion_jobs`.
