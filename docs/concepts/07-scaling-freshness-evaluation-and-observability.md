# 07 — Scaling, Caching, Evaluation Engineering & Observability

> **Diagrams Covered**: Diagram 3/3 (Sections E, F, G, H).
>
> **Core Engineering Problem**: How do you run a RAG platform that stays **fast** during a 50,000-doc bulk re-index, **measurable** on every PR so quality never silently regresses, **cost-predictable** per tenant, and **debuggable in under 2 minutes** when someone complains about a single bad answer?

---

## 1. Two-Plane Scaling & Performance

Never couple ingestion throughput and query latency onto the same worker pool, DB connection pool, or autoscaler.

```mermaid
flowchart TB
    subgraph ING["INGESTION PLANE — Optimize for THROUGHPUT (docs/hour · minutes of lag OK)"]
        direction LR
        IW["Connectors & Ingestion Workers<br/>(Scale on QUEUE DEPTH)"]
        EW["Embedding Workers<br/>(Batching · Capped by provider RPM/TPM)"]
        MQ[("Message Broker<br/>(Kafka / SQS — workload smoothing)")]
        OS[("Object Storage<br/>(Large files & OCR artifacts)")]
        IW --> MQ --> EW --> OS
    end

    subgraph SRV["SERVING PLANE — Optimize for LATENCY (p95 · TTFT < 1.2s)"]
        direction LR
        API["Stateless API Instances<br/>(HPA on CPU / concurrency)"]
        RET["Retrieval Services<br/>(Vector cluster ‖ Sparse cluster)"]
        RNK["Reranking Workers<br/>(GPU/CPU pool · Scale on p95 latency)"]
        GW["LLM Gateway<br/>(Rate limits · Circuit breakers · Fallbacks)"]
        API --> RET --> RNK --> GW
    end
```

### Shared Infrastructure Rules (Where Multi-Tenant Outages Hide)
1. **Separate connection pools & read/write separation**: A bulk re-index saturating Postgres/OpenSearch write threads will spike online search p95 from `40ms → 4s`! Use dedicated read replicas (serving) vs primary (ingestion), and cap ingestion concurrency per tenant.
2. **Redis Caching — ONLY Where Safe (Zero Cross-Tenant Poisoning!)**:
   - **Embedding cache** (safe across tenants *only* for exact text + model + version if policy permits — safest to scope by `tenant_id` too!):
     ```text
     emb:{tenant_id}:{model_name}:{model_ver}:{dim}:{sha256(normalized_text)}
     ```
   - **Retrieval / Query cache** (must include the complete authorization and query context):
     ```text
     qry:{tenant_id}:{sha256(canonical_entitlements)}:{max_classification}:{filters_hash}:{index_epoch}:{model_version}:{sha256(query)}
     ```
   - **Gotcha**: If the cache key omits effective entitlements or other authorization inputs, User B (`grp:eng`) may receive User A's (`grp:finance`) cached answer. Include an index epoch or reliably invalidate entries on document/ACL changes. If authorization state cannot be represented safely, use a user-scoped key or do not cache results.
   - Cache keys are security boundaries, not just performance hints. Prefer cache misses or user-specific retrieval cache entries until ACL-effective membership and index epochs are cryptographically/operationally stable. Never cache raw restricted evidence in Redis if it is outside the tenant's retention, encryption, and residency controls.
3. **LLM Gateway Resilience**:
   - **Per-tenant token buckets** (prevent one runaway script from exhausting org API quota).
   - **Circuit breakers + provider fallbacks** (e.g., if primary Azure region returns 5xx/429 spikes → fail over to approved secondary region/model honoring residency rules!).
   - **Batching on both planes** (chunk embedding batches on ingest; batched candidate pairs on rerank).

---

## 2. Evaluation & Quality Measurement (The Engineering Compass)

> **Golden Rule (Diagram 3/3, Section G)**: *Measure retrieval and generation **separately**. A missing document is a retrieval failure; a wrong answer from the right context is a generation failure.*

### Two Evaluation Loops

```text
OFFLINE EVALUATION (Pre-Release / CI Gate)
  Golden Dataset (50–500 curated Q+A + relevant chunk_ids per tenant/domain)
       │
       ├── Run on EVERY change to: chunking · embedding model · RRF/weights · reranker · prompt · LLM
       ▼
  Regression Report (Diff vs baseline) ──▶ Block deploy if Recall@20 or Faithfulness drops!

ONLINE PRODUCTION MONITORING (Continuous)
  Live Queries ──▶ TTFT, retrieval/rerank/LLM latency, tokens, cost/query, freshness lag
       │
       └── User Feedback (👍/👎 + comment + trace_id) ──▶ Human Triage ──▶ NEW Golden Eval Case!
```

### A. Retrieval Metrics (With Worked Numerical Example)

Suppose for a query *"EMEA hotel limit?"*, the **ground-truth relevant chunks** are **`{A, B, C}`** (3 relevant chunks total), and our retriever returns this ranked top-5 list:

```text
Rank 1: A  (relevant,   grade = 2)
Rank 2: X  (irrelevant, grade = 0)
Rank 3: B  (relevant,   grade = 1)
Rank 4: Y  (irrelevant, grade = 0)
Rank 5: Z  (irrelevant, grade = 0)
```
*(Notice chunk `C` was missed completely!)*

| Metric | Formula | Intuition | Worked Value (for Top-5 above) |
| --- | --- | --- | --- |
| **`Recall@K`** | $\frac{\|\text{Relevant} \cap \text{Top-}K\|}{\|\text{Relevant}\|}$ | *"Of all relevant chunks that exist, what fraction did we find?"* (Most critical metric *before* reranking!) | $\frac{\|\{A, B\}\|}{3} = \mathbf{0.667}$ |
| **`Precision@K`** | $\frac{\|\text{Relevant} \cap \text{Top-}K\|}{K}$ | *"Of the K chunks we returned, what fraction are actually useful?"* (Low precision = noisy prompt!) | $\frac{2}{5} = \mathbf{0.400}$ |
| **`MRR`** (Mean Reciprocal Rank) | $\frac{1}{\|Q\|}\sum_{q}\frac{1}{\text{rank}_1(q)}$ | *"How high up was the FIRST relevant hit?"* (`1.0` = rank 1, `0.5` = rank 2) | First hit at rank 1 → $\frac{1}{1} = \mathbf{1.000}$ |
| **`NDCG@K`** | $\frac{\text{DCG@}K}{\text{IDCG@}K}$, where $\text{DCG}=\sum_{i=1}^{K}\frac{2^{\text{rel}_i}-1}{\log_2(i+1)}$ | Rewards placing the **most relevant** chunks at the very top with graded relevance (`0/1/2`) | See calculation below |

**`NDCG@5` Step-by-Step**:
- Actual `DCG@5`:
  $$\frac{2^2 - 1}{\log_2(2)} + \frac{0}{\log_2(3)} + \frac{2^1 - 1}{\log_2(4)} + 0 + 0 = \frac{3}{1} + \frac{1}{2} = \mathbf{3.50}$$
- Ideal ordering `[A(2), B(1), C(1)]` → `IDCG@5` (assuming `C` has grade 1):
  $$\frac{3}{\log_2(2)} + \frac{1}{\log_2(3)} + \frac{1}{\log_2(4)} = 3.00 + 0.631 + 0.50 = \mathbf{4.131}$$
- `NDCG@5` = $3.50 / 4.131 = \mathbf{0.847}$!

### B. Generation Metrics (Groundedness & Utility)

| Metric | Question It Answers | How It Is Measured |
| --- | --- | --- |
| **Faithfulness** | Are *every single claim's* facts strictly entailed by the retrieved chunks? | Decompose answer into atomic claims → verify each via NLI / LLM-as-judge (`supported / total`) |
| **Answer Relevance** | Does the answer actually address the user's question (vs evading or rambling)? | LLM-as-judge rubric (or reverse-question embedding similarity) |
| **Context Relevance** | Were the retrieved chunks passed to the LLM focused, or mostly filler noise? | Fraction of context sentences relevant to the query |
| **Citation Correctness** | Do `[S#]` markers exist in `citation_map` **AND** actually support the attached sentence? | Deterministic ID check (100% online) + claim-to-chunk judge check (offline/sampled) |
| **Unsupported-Claim Rate** | What % of factual claims in answers have *no* backing in `<evidence>`? | `1 - Faithfulness`; define a target from the domain's risk tolerance and measured baseline |

### Building a Great Golden Dataset (Don't Rely Only on Synthetic Qs!)
Include these 6 categories in every eval suite:
1. **Semantic / paraphrased queries** (tests Dense branch)
2. **Exact codes, IDs, SKUs, acronyms** (`EXP-2026-409`, tests Sparse BM25 branch)
3. **Multi-hop / multi-document synthesis** (policy rule in Doc A + exception in Doc B)
4. **Version / temporal queries** (*"what was the 2023 limit vs 2024?"*)
5. **Unanswerable / out-of-KB queries** (verifies abstention — zero hallucination!)
6. **ACL & prompt-injection adversarial tests** (verifies 0 unauthorized leaks & 0 hijacks)

---

## 3. Observability & Distributed Tracing

### One Trace Per Query (`trace_id` Propagated Across Every Span)

```text
trace_id: 9f4c2a1b...   tenant_id: t_acme   user_id: u_17   total: 1,420ms   TTFT: 690ms
────────────────────────────────────────────────────────────────────────────────────────────
user_query            [████████████████████████████████████████████████████████████] 1,420ms
├─ query_transform    [████]                                                            95ms
├─ permission_filter  [██]                                                              25ms
├─ vector_retrieval        [██████]                                                    110ms ┐ parallel!
├─ keyword_retrieval       [████]                                                       75ms ┘
├─ fusion                        [█]                                                    12ms
├─ reranking                      [████████]                                           165ms
├─ context_assembly                         [██]                                        28ms
├─ llm_generation                             [██████████████████████████████████]     940ms (TTFT +245ms)
└─ final_validation_sse                                                          [██]   45ms
────────────────────────────────────────────────────────────────────────────────────────────
0ms                  250ms                 500ms                 1,000ms              1,420ms
```

*(Vector and keyword spans run **in parallel** — total retrieval wall-clock is `110ms`, not `185ms`!)*

### Complete Telemetry Pillars
- **Structured centralized logs**: JSON with `trace_id`, `tenant_id`, `stage`, `latency_ms`, `status`.
- **Distributed tracing (OpenTelemetry)**: Export spans to Tempo / Jaeger / Langfuse / Phoenix.
- **Ingestion monitoring**: Connector health, last sync age, DLQ depth, embedding failure rates, OCR ratio.
- **Retrieval + reranking traces**: Record `chunk_id`s, branch origins (`dense`/`sparse`/`both`), raw scores, RRF scores, reranker scores, and dropped counts (threshold vs dedupe vs ACL re-check!).
- **LLM request logs**: Model, provider, region, prompt/completion tokens, cache-hit tokens, latency, TTFT, finish reason, estimated **\$ cost per query**.
- **Citation validation results**: Counts of valid citations, stripped phantom `[S#]` tags, and abstention triggers.
- **Security audit events** (separate immutable sink / SIEM): Access denials, cross-tenant rejections, PII redactions, egress blocks, prompt-injection flags, and denied tool calls.

### Privacy-Safe Observability Rule (Critical!)
> **Traces and standard ops logs should avoid raw restricted document text.** IDs, hashes, scores, and timings may themselves be sensitive and need tenant-aware access controls, retention limits, and redaction.
> Logs must obey the same tenant isolation, RBAC, and retention requirements as the source documents. Otherwise observability systems can become an unguarded copy of sensitive data.

### Stage-by-Stage Debugging Checklist (From a Single `trace_id`)
1. **Indexed & fresh?** Check `documents.active_version`, `ingestion_lag`, and DLQ.
2. **In top-50 of Dense OR Sparse?** If NO → retrieval recall issue (chunking, embedding, BM25 analyzer, or query rewrite).
3. **Survived RRF fusion & rerank top-8?** If NO → ranking issue (RRF `k`/weights, reranker score threshold, or near-dedupe).
4. **In final context?** If NO → token budget cut-off, ACL re-check drop, or ordering truncation.
5. **Used faithfully & cited by LLM?** If NO → generation/grounding issue (prompt instructions, contradiction handling, or model tier).
