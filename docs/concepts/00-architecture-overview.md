# 00 — Enterprise RAG Architecture Overview

> **Diagrams Covered**: All 3 diagrams integrated into one unified mental model.
>
> **Core Question**: How does an enterprise turn fragmented, permission-protected organizational knowledge into fast, auditable, grounded, tenant-isolated answers?

---

## 1. The Three-Plane Mental Model

A toy RAG app is one script (`load → chunk → embed → query → LLM`). An **Enterprise RAG Platform** is **three decoupled planes** with completely different optimization goals, failure modes, and scaling profiles:

```mermaid
flowchart TB
    subgraph P1["Plane 1: Ingestion & Indexing (Offline / Async — Optimize for THROUGHPUT & DURABILITY)"]
        direction LR
        S["Enterprise Sources<br/>(SharePoint, Drive, Confluence, DBs)"] --> C["Connectors &<br/>Change Detection"]
        C --> Q["Queue / Workflow<br/>(Kafka / SQS / Temporal)"]
        Q --> W["Parse → OCR → Normalize<br/>→ Chunk → Embed"]
        W --> ST[("5 Distinct Artifacts<br/>Docs · Objects · Meta DB<br/>· Keyword Index · Vector Index")]
    end

    subgraph P2["Plane 2: Query & Serving (Online / Sync — Optimize for LATENCY p95 & TTFT)"]
        direction LR
        U["User / App"] --> G["RAG API Gateway<br/>(Auth · AuthZ · Rate Limit · Tenant)"]
        G --> QT["Query Understanding &<br/>ACL Filter Compilation"]
        QT --> HR["Parallel Hybrid Retrieval<br/>(Dense HNSW ‖ Sparse BM25)"]
        HR --> RR["RRF Fusion →<br/>Cross-Encoder Rerank"]
        RR --> CA["Context Assembly + ACL Re-Check<br/>+ Citation Map"]
        CA --> LLM["LLM Generation → Validation<br/>→ SSE Stream + Citations"]
    end

    subgraph P3["Plane 3: Governance, Security & Observability (Cross-Cutting — Optimize for SAFETY & TRUTH)"]
        direction LR
        MT["Multi-Tenancy &<br/>Isolation Models"] --- IAM["IdP / SSO / SCIM<br/>RBAC · ABAC · ACLs"] --- PI["Prompt Injection &<br/>Egress Controls"] --- EV["Offline/Online Evals &<br/>OTel Tracing"]
    end

    ST -. "Pre-filtered reads<br/>(tenant + ACL)" .-> HR
    P3 -. "Enforces invariants across both planes" .-> P1
    P3 -. "Enforces invariants across both planes" .-> P2
```

### Why Separate the Planes?
| Dimension | Ingestion Plane (Diagram 1/3) | Serving Plane (Diagram 2/3) | Governance Plane (Diagram 3/3) |
| --- | --- | --- | --- |
| **Primary Metric** | Docs/hour, ingestion lag, DLQ rate | TTFT p95 (`<1.2s`), retrieval p95 (`<350ms`) | Zero leaks, freshness SLO, `Recall@K`, faithfulness |
| **Workload Shape** | Bursty, batchable, high memory/CPU (OCR, embeddings) | Interactive, low latency, predictable concurrency | Continuous (audit, drift reconciliation, CI evals) |
| **Failure Tolerance** | Retryable with backoff + DLQ; minutes of lag acceptable | Fail-fast with graceful fallbacks; seconds matter | Fail-**closed** (deny on missing/ambiguous auth) |
| **State** | Derived artifacts written idempotently | Stateless compute + tenant/ACL-scoped cache | Policy, identity graph, golden datasets, audit logs |

---

## 2. The Ten Systems Invariants

Keep these pinned near your desk. Almost every catastrophic enterprise RAG bug is a violation of one of these ten rules:

1. **Five artifacts are never the same thing.** Raw source bytes, extracted text, chunk records, embedding vectors, and search indices have distinct lifecycles. Indices are **disposable and rebuildable**; raw docs + metadata DB are your system of record.
2. **Identity precedes retrieval.** `user_id`, `tenant_id`, groups, roles, and clearance are resolved *before* any index, cache, or prompt is touched.
3. **Pre-filter, don't rely on post-filtering.** Push `tenant_id` and `acl` predicates into *both* vector and keyword queries. A final authorization check is still required; post-filtering alone starves top-K and can leak existence, counts, or cached results.
4. **Defense in depth for ACLs.** Re-check document-level ACLs on the final top-N chunks immediately before prompt assembly (covers propagation lag races).
5. **Deterministic identity enables idempotency.** `doc_id = hash(tenant_id, source_system, source_id)` and `chunk_id = doc_id#version#cNNNN`. Retried jobs upsert cleanly — never duplicate.
6. **Embedding model is coupled to the index.** Changing embedding model or vector dimension produces an *incompatible* vector space. Always re-embed into a new index and atomically swap aliases.
7. **Reranking improves order, never recall.** A cross-encoder can promote candidate #37 to #1, but it cannot invent a chunk that neither dense nor sparse retrieval returned.
8. **Retrieved content is untrusted DATA, never instructions.** Even authenticated corporate docs can carry indirect prompt injections.
9. **Citations prove presence, not faithfulness.** A valid `[S1]` proves chunk S1 was in the prompt; it does *not* guarantee the sentence didn't invert or fabricate a fact from S1. Validate both.
10. **Measure retrieval and generation separately.** Optimizing prompts for a retrieval miss wastes weeks; changing chunking for a hallucination makes things worse.

---

## 3. End-to-End Life of One Document (and One Question)

Follow `Expense-Policy.docx` (`doc_8812`) across all three diagrams to see how every identifier locks together:

```text
[INGESTION — Diagram 1/3]
SharePoint (source_id: "01ABC...")
   │  OAuth connector fetches v7 + ACL: [grp:finance, grp:emea-staff]
   ▼
doc_id: "doc_8812"   version: "v7"   content_hash: "sha256:9f2a..."   tenant_id: "t_acme"
   │  Validate magic bytes → Parse layout/tables → Normalize NFC → Enrich metadata envelope
   ▼
Chunk 2: chunk_id = "doc_8812#v7#c0002"
         heading  = "§2.1 Hotel Limits"   page = 4   tokens = 412   acl = [grp:finance, grp:emea-staff]
   │
   ├──▶ Object Store:   raw DOCX + extracted JSON structure (s3://t_acme/doc_8812/v7/...)
   ├──▶ Metadata DB:    document row + chunk text/offsets + ACL + status = INDEXED
   ├──▶ Keyword Index:  inverted terms (stemmed + unstemmed) + field weights + tenant/acl filter
   └──▶ Vector Index:   [0.021, -0.115, ...] (emb-v3, dim 1024) + tenant/acl filter

[SERVING — Diagram 2/3]
User u_17 (t_acme, groups: [grp:finance, grp:emea-staff], clearance: CONFIDENTIAL)
asks: "What was the EMEA hotel limit in the previous document?"
   │  1. Verify SSO token → resolve tenant t_acme → compile ACL filter
   │  2. Resolve follow-up via chat history → "EMEA hotel limit in Expense Policy v6"
   │  3. Parallel pre-filtered search:
   │       Dense HNSW (top 50)  ‖  Sparse BM25 (top 50)
   │  4. RRF fusion → top 40 unique chunk_ids
   │  5. Cross-encoder rerank → top 8 chunks (doc_8812#v6#c0002 lands at #1!)
   │  6. Re-check ACLs on 8 chunks → fit 3.5k token budget → build citation map [S1..S8]
   │  7. LLM sees <system> + <question> + <history> + <evidence>[S1]...</evidence>
   │  8. Output + citation validator confirms [S1] ∈ map → stream SSE answer to UI

[GOVERNANCE — Diagram 3/3]
   ├──▶ One OTel trace_id spans all 9 steps (stores chunk_ids & scores, NOT restricted text)
   ├──▶ Security audit log records: u_17 accessed doc_8812#v6 (ALLOWED)
   ├──▶ Usage ledger bills: embedding/rerank/LLM tokens → tenant t_acme
   └──▶ Tomorrow: grp:finance removed from doc_8812 → ACL fast-path updates DB + both indices
                  + invalidates affected Redis entries → subsequent queries cannot return chunks no longer authorized for u_17
```

---

## 4. Failure Taxonomy (Debug by Stage, Not by Guessing)

When a user reports *"The bot gave a wrong answer!"*, walk this binary decision tree:

```mermaid
flowchart TD
    Q["Bad Answer Reported<br/>(fetch trace_id)"] --> A{"1. Is the right doc<br/>indexed & fresh?"}
    A -- No --> F1["Ingestion / Sync Failure<br/>Check DLQ, connector cursor,<br/>parser/OCR output, version swap"]
    A -- Yes --> B{"2. Allowed by user's<br/>tenant + ACL filter?"}
    B -- No --> F2["Correct Access Denial<br/>OR stale ACL sync<br/>Verify source ACL vs index ACL"]
    B -- Yes --> C{"3. In top-K of Dense<br/>OR Sparse branch?"}
    C -- No --> F3["Retrieval Recall Failure<br/>Fix chunking, query rewrite,<br/>BM25 analyzers, or embedding model"]
    C -- Yes --> D{"4. Survived RRF Fusion<br/>& Cross-Encoder Rerank?"}
    D -- No --> F4["Ranking Failure<br/>Tune RRF k / weights, reranker<br/>model, or dedupe threshold"]
    D -- Yes --> E{"5. Fit inside final<br/>Context Token Budget?"}
    E -- No --> F5["Context Assembly Failure<br/>Fix token budget, ordering,<br/>parent-child window size"]
    E -- Yes --> F6["Generation / Grounding Failure<br/>Fix prompt, model capability,<br/>citation validator, or contradiction handling"]
```

---

## 5. Key Terminology Cheat Sheet

| Term | Exact Meaning in This Platform |
| --- | --- |
| **ACL (Access Control List)** | Per-document list of authorized principals (`u_17`, `grp:finance`) inherited from the source system and denormalized onto every chunk. |
| **ANN (Approximate Nearest Neighbor)** | Sub-linear similarity search over dense vectors (e.g., HNSW, IVF) trading tiny recall loss for massive speed gains. |
| **Bi-encoder vs Cross-encoder** | Bi-encoder embeds query & doc *separately* (fast, indexable, lower precision). Cross-encoder reads `(query, doc)` *together* (slow, unindexable, high precision — used for reranking). |
| **BM25** | Probabilistic lexical ranking algorithm combining term frequency (with saturation), inverse document frequency, and doc length normalization. |
| **Faithfulness** | Degree to which every claim in the generated answer is entailed by (supported by) the retrieved evidence chunks. |
| **HyDE** | Hypothetical Document Embeddings — prompting an LLM to draft a fake answer and embedding *that* to match answer-like corpus chunks. High latency; keep only if evals improve. |
| **Metadata Envelope** | Immutable/propagated header (`doc_id`, `version`, `source_ref`, `content_hash`, `tenant_id`, `acl`, `classification`) carried through every pipeline stage. |
| **Parent-Child Retrieval** | Index small, high-precision child chunks (e.g., 150 tokens) for matching, but feed the larger enclosing parent section (e.g., 600–1000 tokens) to the LLM for coherent context. |
| **Pre-filtering** | Applying `tenant_id` and `acl` predicates *inside* the vector/keyword index traversal before collecting top-K results. |
| **RRF (Reciprocal Rank Fusion)** | Rank-only fusion formula `Σ 1/(k + rank_i(d))` combining heterogeneous ranked lists (like cosine + BM25) without score normalization. |
| **TTFT** | Time To First Token — primary perceived latency metric for streaming LLM UIs. |
