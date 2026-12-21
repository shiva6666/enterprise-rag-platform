# Day 0 Learnings: Enterprise RAG Architecture

> **Source**: `docs/concepts/00-architecture-overview.md`, plus follow-up deep dives.
> **Legend**: Items marked **(ext)** are standard industry practice or design reasoning I added on top of the doc. Everything else comes directly from the doc.
> **Core question**: How does an enterprise turn fragmented, permission-protected knowledge into fast, auditable, grounded, tenant-isolated answers?

---

## 1. The big picture: three planes

A toy RAG app is one script (`load → chunk → embed → query → LLM`). An enterprise platform is **three decoupled planes** with different goals.

| Plane | Job | Optimizes for | On failure |
|---|---|---|---|
| **1. Ingestion** (offline/async) | Pull docs, parse, chunk, embed, index | Throughput, durability | Retry with backoff, then DLQ. Minutes of lag is OK |
| **2. Serving** (online/sync) | Answer a question | Latency (TTFT p95 < 1.2s, retrieval p95 < 350ms) | Fail fast, degrade gracefully |
| **3. Governance** (cross-cutting) | Tenancy, identity, ACLs, injection defense, evals, tracing | Safety, correctness | Fail **closed** (deny when unsure) |

Plane 3 is not a pipeline stage. It enforces rules across the other two.

**Analogy**: a library with (1) librarians who stock shelves, (2) a help desk that answers questions, (3) security and quality control over both.

---

## 2. The ten systems invariants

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

## 3. Life of a question (Plane 2)

1. **Gateway**: verify SSO token, resolve tenant, rate limit.
2. **Query understanding**: rewrite follow-ups using chat history, compile ACL filter.
3. **Hybrid retrieval**: dense (HNSW) and sparse (BM25) in parallel, top 50 each.
4. **RRF fusion**: merge ranked lists, about 40 unique chunks.
5. **Cross-encoder rerank**: pick the top 8.
6. **Context assembly**: ACL re-check, fit token budget (~3.5k), build citation map `[S1..S8]`.
7. **LLM generation**, then citation validation, then SSE stream.

**Worked example**: `Expense-Policy.docx` becomes `doc_8812`, version `v7`, chunk `doc_8812#v7#c0002`. ACL is copied onto every chunk. It is written to four stores: object store, metadata DB, keyword index, vector index. A query for "the previous document" targets `v6`, so old versions stay indexed and are selected by a version predicate.

---

## 4. Debugging a bad answer (walk in order)

| # | Question | If "no" |
|---|---|---|
| 1 | Is the right doc indexed and fresh? | Ingestion/sync failure (DLQ, cursor, parser/OCR, version swap) |
| 2 | Did tenant + ACL filter allow it? | Correct denial, or stale ACL sync |
| 3 | In dense or sparse top-K? | **Recall failure** (chunking, query rewrite, BM25 analyzers, embedding model) |
| 4 | Survived RRF + rerank? | **Ranking failure** (RRF k/weights, reranker, dedupe) |
| 5 | Fit in the token budget? | Context assembly failure |
| all yes | Answer still wrong | Generation/grounding failure (prompt, model, validator) |

---

## 5. Glossary

| Term | Meaning |
|---|---|
| **ACL** | Per-document list of authorized principals, inherited from source, denormalized onto every chunk |
| **ANN** | Approximate Nearest Neighbor: sub-linear vector search trading tiny recall for big speed (HNSW, IVF) |
| **Bi-encoder** | Embeds query and doc separately. Fast, indexable, less precise |
| **Cross-encoder** | Reads (query, doc) together. Slow, unindexable, most precise. Used for rerank |
| **BM25** | Lexical ranking: term frequency (saturating) + IDF + length normalization |
| **RRF** | Rank-only fusion: `Σ 1/(k + rank_i(d))`. No score normalization needed |
| **Faithfulness** | Every claim in the answer is supported by retrieved evidence |
| **HyDE** | Embed an LLM-drafted fake answer to find answer-like chunks. Adds latency, so keep only if evals improve |
| **Metadata envelope** | Header carried through every stage: `doc_id`, `version`, `source_ref`, `content_hash`, `tenant_id`, `acl`, `classification` |
| **Parent-child retrieval** | Match on small child chunks (~150 tok), send the larger parent (600-1000 tok) to the LLM |
| **Pre-filtering** | Apply tenant/ACL predicates inside index traversal, before collecting top-K |
| **TTFT** | Time To First Token, the main perceived-latency metric |
| **DLQ** | Dead-letter queue for jobs that exhausted retries |
| **p95** | 95% of requests are faster than this value |
| **SCIM** | Protocol that syncs users/groups from the IdP so revocations propagate |
| **RBAC / ABAC** | Role-based / attribute-based access control |
| **SSE** | Server-Sent Events: one-way streaming of tokens over HTTP |

---

## 6. Ingestion deep dive (ext)

**Four stores, no shared transaction.** One document fans out to object store, metadata DB, keyword index, vector index. Track state in the metadata DB:

```
PENDING → PARSED → CHUNKED → EMBEDDED → INDEXED   (+ FAILED / SUPERSEDED / TOMBSTONED)
```

- **Write order**: object store, then metadata DB, then indices. Indices are derived, so a crash leaves a doc that isn't `INDEXED` yet and a retry or reconciler finishes it.
- **Deletes need tombstones.** Use source delta APIs (Graph delta tokens, Drive `changes.list`) that report deletions. Otherwise deleted docs stay searchable (a compliance bug).
- **Chunk-level diffing**: hash each chunk's text and reuse the stored embedding if unchanged. This is the biggest embedding-cost saver.
- **Pipeline**: parse, OCR, normalize (Unicode NFC), chunk, embed.

**Chunking guidance**

| Strategy | Pros | Cons |
|---|---|---|
| Fixed tokens + overlap | Trivial | Cuts mid-sentence and mid-table |
| Structure-aware (headings, then paragraphs) | Coherent chunks | Needs good parsing |
| Semantic (split on similarity drop) | Topical coherence | Extra cost, tuning-sensitive |

- Count tokens with the **embedding model's tokenizer**.
- **Prepend the heading path** to embedded text (`"Expense Policy > §2.1 Hotel Limits\n..."`).
- Treat tables as atomic units. Never split a row.
- With parent-child, **dedupe by `parent_id`** after retrieval so one parent doesn't eat several slots.

---

## 7. Retrieval deep dive (ext)

**Embeddings**
- L2-normalized vectors make cosine equal to dot product (cheapest op).
- Many models are asymmetric (different prefix for query vs document). Using the wrong one silently hurts recall.

**Memory math (1M chunks x 1024 dims)**

| Representation | Size |
|---|---|
| float32 | ~4.1 GB |
| int8 quantized | ~1 GB |
| binary | ~128 MB (needs rescoring with full vectors) |

**HNSW knobs**: `M` (links per node), `efConstruction` (build quality), `efSearch` (runtime recall-vs-latency dial, tune against the golden set).

**Filtered HNSW is hard.** The graph is built over all vectors. A restrictive filter makes traversal reject most nodes, so recall drops or latency spikes. Mitigations: exact scan when filter cardinality is small, filter-aware graph/traversal (Qdrant, ACORN, pgvector iterative scan), or **partition per tenant**.

**BM25**

```
score(q,d) = Σ_t IDF(t) · f(t,d)(k1+1) / ( f(t,d) + k1(1 − b + b|d|/avgdl) )
```

`k1` ≈ 1.2-2.0 (saturation), `b` ≈ 0.75 (length normalization). In a shared multi-tenant index, IDF and avgdl are polluted by other tenants' corpora.

**RRF (k = 60)**

```python
def rrf(rankings, k=60):
    scores = defaultdict(float)
    for ranking in rankings:
        for rank, cid in enumerate(ranking, 1):
            scores[cid] += 1.0 / (k + rank)
    return sorted(scores, key=scores.get, reverse=True)
```

Small `k` rewards top-1 heavily. Large `k` flattens it so agreement between lists matters more. Weighted RRF is possible. Tune against Recall@K.

**The funnel**: 50 dense + 50 sparse → ~40 fused → 8 reranked. A recall miss upstream can't be fixed by the reranker.

**Latency budget (illustrative)**

| Stage | ~p95 |
|---|---|
| Auth + ACL compile (cached) | 10-20 ms |
| Query embedding | 20-40 ms |
| Dense and sparse (parallel, so max not sum) | 40-80 ms |
| Fusion | < 5 ms |
| Rerank (40 pairs, GPU) | 80-150 ms |
| ACL re-check (DB) | 5-15 ms |

An LLM query-rewrite alone costs 150-300 ms, so rewrite only when there is chat history, use a small model, or skip for self-contained questions.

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

## 8. Security deep dive (ext)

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
|---|---|---|---|
| Pooled (shared index + filter) | Logical only | Lowest | Filtered-HNSW issue, noisy neighbors, shared BM25 stats |
| Bridge (index per tenant) | Strong | Medium | Per-tenant tuning/deletion, many indices to run |
| Silo (cluster/account per tenant) | Strongest | Highest | BYOK, data residency, regulated customers |

Per-tenant deletion (GDPR, termination) is a trivial drop in bridge/silo and painful in pooled.

---

## 9. Generation and validation (ext)

- **Token budget**: decide how many chunks fit and their order. Put the strongest evidence first (models use the start and end of long context better than the middle).
- **Citation map**: label chunks `[S1..S8]`, map back to `chunk_id` in code.
- **Validation vs streaming tension**: full validation before streaming hurts TTFT.
  - *Inline, cheap*: check each `[S#]` against the map as it is emitted.
  - *Async, expensive*: claim-level faithfulness check (NLI or LLM judge) alongside or after the stream, used for flagging, logging, and evals.

---

## 10. Embedding model migration (ext)

1. Create new index (`chunks_emb_v4`) with the new dimension and metric.
2. **Dual-write** new and changed chunks, backfill from stored chunk text (no re-parse).
3. Compare Recall@K / nDCG on the golden set.
4. **Atomically repoint the alias.** Record the embedding model ID in index metadata so the query path asserts it matches.
5. Keep the old index for rollback, drop later.

This works because the metadata DB holds chunk text, so the vector index is truly disposable.

---

## 11. Evals and observability (ext)

- **Retrieval**: Recall@K, MRR, nDCG. **Generation**: faithfulness, answer relevance, citation precision/recall.
- **Golden dataset** run in CI as a gate.
- Chunk IDs change when you re-chunk, so label at **document + section/span** level and map to chunks at eval time.
- **OTel**: one `trace_id` across all stages, one span per stage, with attributes like `index_alias`, `embed_model`, `efSearch`, `candidate_count`, `chunk_ids`, scores. **Never log chunk text.**
- **Freshness SLO**: e.g. "95% of source changes searchable within N minutes."

---

## 12. Document versioning and concurrent updates (ext)

### 12.1 The problem

Several versions of one document can be in flight at once. The two key rules:

- **Writing is not visibility.** Jobs may write chunks freely. Only chunks of `current_version` are visible to queries.
- **One atomic, guarded commit decides what is live.**

Versioned chunk IDs (`#v1#`, `#v2#`) mean concurrent jobs never collide on keys. The remaining problem is deciding which version is visible.

### 12.2 The bug to prevent: out-of-order completion

```
t0  v1 job starts
t1  v2 arrives, v2 job starts
t2  v2 finishes first → marked current
t3  v1 finishes late  → marked current   <-- stale data wins, no error
```

### 12.3 The fix: guarded commit (compare-and-set)

```sql
UPDATE documents
SET    current_version = :v, status = 'INDEXED'
WHERE  doc_id = :doc_id
  AND  current_version < :v      -- never go backwards
  AND  target_version  = :v;     -- only if I'm still the intended version
-- rows_affected = 0 → superseded; discard work, schedule cleanup
```

Use the source's version if strictly ordered, otherwise assign your own **monotonic ingest sequence** (restores/rollbacks can make source versions go backwards).

### 12.4 Scenario: v1 live, v2 processing, v3 arrives

**Decision: supersede v2, don't finish it. v1 stays live throughout.**

1. **Record intent first**: `UPDATE documents SET target_version = 3 WHERE doc_id = :id AND target_version < 3`. The DB is the single source of truth.
2. **Cancel v2 as best effort.** Cancellation is an optimization, not a guarantee.

| Layer | What it does | Can it fail? |
|---|---|---|
| Cooperative cancel | v2 checks `target_version` at stage boundaries and exits early | Yes (only between stages) |
| Queue coalescing | Per-doc ordering (Kafka key = `doc_id`, SQS FIFO group, Temporal workflow ID) drops queued older work | Yes (doesn't stop a running job) |
| **Guarded commit (fencing)** | Final flip only succeeds if still newest | **No, this is the safety net** |

3. **Defend against stale/zombie workers**
   - **Fencing token** (version + attempt) on every write.
   - **Leases and heartbeats** so a vanished worker's job is reaped.
   - **Idempotent writes**: a zombie v2 only writes invisible `#v2#` chunks, which GC removes.
4. **Coalesce bursts**: if v3, v4, v5 arrive quickly, index only the latest.
5. **Reuse v2's work**: key chunks by `content_hash`, so unchanged chunks are reused by v3 instead of re-embedded. Cancelling v2 wastes little.

### 12.5 Timeline

```
t0  v1 live          current=1  target=1
t1  v2 arrives       current=1  target=2   v2 job starts
t2  v3 arrives       current=1  target=3   v2 told to cancel, v3 starts
t3  v2 hits a stage boundary → sees target=3 → exits, SUPERSEDED
t4  v3 finishes      CAS passes → current=3   (v3 live)
t5  zombie v2 tries to commit → target≠2 → rejected
t6  GC removes v2 chunks (and v1 after retention)
```

Users see v1, then v3. v2 is never visible.

```mermaid
flowchart TB
    A["v1 job (slow)"] --> G
    B["v2 job (fast)"] --> G
    G{"Gate: is my version newer<br/>than current AND target?"}
    G -- yes --> L["Goes live"]
    G -- no --> D["Discarded, cleaned up later"]
```

### 12.6 Edge cases

- **v3 fails permanently**: keep v1 live, flag the doc, DLQ + alert, retry. Don't silently fall back to v2 (it was already superseded). If you want "latest successfully indexed," make it an explicit policy for versions that fully reached `INDEXED`.
- **v2 already at commit when v3 arrives**: the CAS decides. `current_version < :v` means v3 always beats v2 if it commits later. Worst case is a brief v2 window, never a regression.
- **Delete event mid-flight**: treat it as version N+1 with a tombstone. Same guard and cancellation.
- **ACL change mid-flight**: track `acl_version` separately and re-read the ACL at commit time so a stale snapshot never overwrites a newer ACL.
- **Same content, new version** (`content_hash` unchanged): skip re-embedding, just bump the pointer.
- **Optional product choice**: let a nearly-finished v2 commit for freshness while v3 is slow. The CAS supports either policy safely.

### 12.7 Cleanup job (cron / background GC)

A cleanup job is needed, but **it cannot replace the guard**.

| Problem | Fixed by cron? |
|---|---|
| Leftover chunks wasting space | Yes |
| Users seeing stale data right now | No (needs version filter + guard) |
| Late v2 overwriting v3 as current | No (needs guarded commit) |

If the guard is missing and a late v2 marks itself current, cron would treat v2 as the truth and delete v3 as "stale," making the wrong state permanent.

**Right split**
- **Query-time `version = current_version` filter + guarded commit**: stale data is never *shown*.
- **Background GC**: stale data is eventually *deleted*.

**GC rules**
- Delete chunks of versions that are neither current nor within the retention window.
- Sweep versions stuck in non-terminal states (`CHUNKED`, `EMBEDDED`) past a timeout (crashed workers).
- Use a **grace period** (e.g. 24h) so in-flight queries and rollbacks aren't broken.
- Make it **idempotent** (delete by `chunk_id`), so overlapping or crashed runs are harmless.

---

## 13. One-liners to remember

- Three planes: stock the shelves, answer questions, guard the building.
- Filter by permission **during** search, not after.
- The reranker can only reorder what retrieval found.
- A citation proves presence, not truth.
- Measure finding and answering separately.
- Writing is not visibility: **write freely, commit once, guarded.**
- Record the latest version first, cancel if you can, always guard the final step.
- Cron deletes stale data later. The guard keeps it from being shown now.

## 14. Open questions to explore next

- How to choose chunk size and overlap for my corpus (and how to evaluate it).
- Tuning `k` and weights in RRF against Recall@K.
- Shared vs per-tenant index: which tenants justify bridge/silo.
- Setting up a golden dataset and a CI eval gate.
- Designing the ACL fast-path and `acl_set_id` caching.
- Implementing the ingestion job runner (stage checks, CAS flip, GC sweep) in Python/FastAPI.
