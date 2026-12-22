# 03 — Embedding Generation, Vector Search & Storage Topology

> **Diagrams Covered**: Diagram 1/3 (Sections E, F).
>
> **Core Engineering Problem**: How do you represent text for *both* semantic meaning and exact lexical precision — and how should you physically separate storage artifacts so indices stay rebuildable, scalable, and upgradeable with zero downtime?

---

## 1. Embedding Generation (Dense Vectors)

An **embedding model** maps variable-length text into a fixed-length vector of floating-point numbers (e.g., `768`, `1024`, `1536`, or `3072` dimensions) where semantically similar passages land close together in vector space.

> **Crucial Distinction**: **Embedding model ≠ Generation LLM.** Embedding models are bi-encoders optimized to encode text into geometry for search; they cannot write answers. Never assume one model vendor or version fits both jobs.

### Geometric Intuition (2D Projection)

```text
          semantic axis: "reimbursement / travel"
                         ▲
                         │   ● "EMEA hotel cap is 200 EUR"
                         │  ●  "lodging allowance per night"   (small angle θ → cos ≈ 0.91)
                         │
  ───────────────────────┼───────────────────────▶ semantic axis: "infrastructure / k8s"
                         │                ● "pod OOMKilled exit 137"
                         │               ●  "container memory limit"
                         ▼
```

### Distance Metrics Compared

| Metric | Formula | Range | When to Use |
| --- | --- | --- | --- |
| **Cosine Similarity** | $\cos(\theta) = \frac{A \cdot B}{\|A\|\|B\|}$ | `[-1, 1]` (1 = identical direction) | Default for text embeddings; ignores vector magnitude |
| **Dot Product (Inner Product)** | $A \cdot B = \sum a_i b_i$ | Unbounded | Identical to cosine when vectors are **L2-normalized** ($\|A\|=1$) — faster CPU/SIMD math! |
| **Euclidean ($L_2$) Distance** | $\|A - B\|_2 = \sqrt{\sum (a_i - b_i)^2}$ | `[0, ∞)` (0 = identical) | Specialized models trained explicitly for $L_2$; monotonic with cosine on unit vectors |

**Normalization Check**: Many APIs (e.g., OpenAI `text-embedding-3-*`) return unit-normalized vectors, while some self-hosted models do *not*. Explicitly L2-normalize vectors in the embedding service if your index uses inner product / cosine optimization.

### Production Embedding Service Checklist
- **Batching**: Group 64–256 chunks per API call (respect both *item count* and *total token* caps per batch) for 5–10× throughput.
- **Token limit safety**: If a chunk exceeds the model's `max_seq_len` (e.g., 512 or 8192 tokens), split cleanly *before* calling the API — silent truncation drops the tail of the chunk invisibly!
- **Rate limiting & backoff**: Handle `429` TPM/RPM limits with token-bucket throttling per tenant + jittered exponential backoff.
- **Embedding cache**: Key by `sha256(normalized_text + model_name + model_version + dims)` so unchanged chunks across re-indexes/duplicates never pay twice.
- **Version stamping**: Every stored vector carries:
  ```json
  {
    "chunk_id": "doc_8812#v7#c0002",
    "embedding_model": "emb-v3",
    "embedding_dim": 1024,
    "tenant_id": "t_acme",
    "acl": ["grp:finance", "u_17"],
    "vector": "<1024-dimensional float array>"
  }
  ```

### Zero-Downtime Embedding Model Upgrade (Blue/Green Alias Swap)
**Never mix vectors from two different models (or dimensions) in the same index!** Even two `1024-dim` models from different providers live in completely unrelated coordinate systems — their dot product is random noise.

```mermaid
flowchart LR
    subgraph LIVE["Before Swap"]
        ALIAS1["Index Alias: chunks_live"] --> IDX1[("chunks_emb_v2<br/>(1024-d, old model)")]
    end

    subgraph BUILD["Dual-Write & Backfill"]
        IDX2[("chunks_emb_v3<br/>(1536-d, new model)<br/>Backfill from Metadata DB")]
    end

    subgraph CUT["Atomic Cutover (After Eval Passes!)"]
        ALIAS2["Index Alias: chunks_live"] --> IDX2
        OLD["chunks_emb_v2 (kept for fast rollback)"]
    end

    LIVE -. "1. Create v3 index & backfill<br/>2. Dual-write live changes<br/>3. Run Golden Eval Suite" .-> BUILD
    BUILD -. "4. Atomic alias flip (0 downtime)" .-> CUT
```

---

## 2. How Vector & Keyword Indices Actually Work Under the Hood

### A. Dense Vector Search — HNSW (Hierarchical Navigable Small World)
Exact brute-force comparison against 10M × 1024-dimensional float32 vectors requires about 41 GB for the raw vectors alone and can take seconds per query. Production vector DBs often use **ANN** (Approximate Nearest Neighbor) graphs such as **HNSW**.

```text
Layer 2 (express highway — few nodes, long jumps):
    (A) ───────────────────────────────▶ (M)

Layer 1 (regional roads — medium density):
    (A) ───────▶ (F) ───────▶ (J) ─────▶ (M) ─────▶ (R)

Layer 0 (local streets — ALL chunks):
    (A)─(B)─(C)─(F)─(G)─(H)─(J)─(K)─(L)─(M)─(N)─(P)─(R)─(Q★)
                                                      ▲
                                             Query lands near Q★ in O(log N)!
```

**Three HNSW knobs every Staff engineer should know**:
- `M` (default 16–32): max edges per node. Higher = better recall, more RAM & slower builds.
- `efConstruction` (default 100–200): search width during indexing. Higher = better graph quality, slower ingest.
- `efSearch` (query-time knob): search width during querying. Raise for higher recall; lower for faster p95 latency.

**The Filtered-ANN Gotcha (Critical for Multi-Tenant ACLs)**:
Suppose Tenant B owns only **0.1%** of chunks in a shared HNSW index.
- **Naive post-filtering**: Traverse HNSW for top-50 globally → drop 49.9 chunks belonging to other tenants → return **0 or 1 result**!
- **Filtered ANN behavior varies by engine**: Some engines apply filters during traversal; others retrieve candidates and continue scanning iteratively until enough filtered results are found. These approaches are not equivalent to exact pre-filtered search. **Benchmark highly selective ACL filters** (e.g., a user matching 0.05% of the corpus) and measure recall as well as latency. Use iterative scans, partitions/namespaces, or exact filtered search when appropriate.

### B. Sparse / Keyword Search — Inverted Index & BM25
Full-text engines (OpenSearch/Elasticsearch/Postgres FTS) build an **inverted index** mapping normalized terms → posting lists of `(doc/chunk_id, term_frequency, positions)`:

```text
"exp-2026" ──▶ [doc_8812#v7#c0002 (tf=2), doc_9001#v1#c0000 (tf=1)]
"emea"     ──▶ [doc_8812#v7#c0002 (tf=3), doc_8812#v7#c0005 (tf=1), ...]
"hotel"    ──▶ [doc_8812#v7#c0002 (tf=4), doc_7100#v3#c0001 (tf=2), ...]
```

**BM25 Scoring Intuition** (why it beats naive TF-IDF):
$$\text{BM25}(q, d) = \sum_{t \in q} \text{IDF}(t) \cdot \frac{f(t, d) \cdot (k_1 + 1)}{f(t, d) + k_1 \cdot \left(1 - b + b \cdot \frac{|d|}{\text{avgdl}}\right)}$$

- **IDF($t$)**: Rare terms (`EXP-2026`) carry huge weight; ubiquitous terms (`policy`, `the`) carry almost none.
- **Term frequency saturation ($k_1 \approx 1.2\text{–}2.0$)**: Appearing 3 times beats 1 time, but appearing 50 times doesn't beat 10 times by 5× (prevents keyword-stuffing domination).
- **Length normalization ($b \approx 0.75$)**: Short focused chunks aren't penalized vs long sprawling chunks.
- **Field weighting**: Boost `title^3`, `section_heading^2`, `body^1`.
- **Dual analyzers (Staff trick)**: Index *both* a **stemmed** field (`reimbursing` → `reimburs`) *and* an **unstemmed/keyword** field (`EXP-2026`, `ERR_OOM_137`, product SKUs) so exact codes never get mangled!

---

## 3. The Five Distinct Storage Artifacts (Never Conflate Them)

This is one of the most important boxes on Diagram 1/3 (Section F):

```mermaid
flowchart TB
    subgraph SOR["System of Record (Durable — Back Up Religiously)"]
        A1[("1. Document Storage<br/>Original docs as fetched<br/>+ parsed structure per version<br/>(v6, v7, v8...)")]
        A2[("2. Object Storage (S3/MinIO)<br/>Large binaries, images,<br/>attachments, OCR JSON artifacts")]
        A3[("3. Metadata Database (Postgres)<br/>Document & version records,<br/>chunk text + offsets, source refs,<br/>ACLs, ingestion status, audit")]
    end

    subgraph DERIVED["Derived & Rebuildable (Disposable — Rebuild From SOR Any Time)"]
        A4[("4. Keyword / Full-Text Index<br/>Inverted index, BM25, field weights,<br/>stemmed + unstemmed fields<br/>(OpenSearch / ES / Postgres FTS)")]
        A5[("5. Vector Index<br/>Chunk embeddings, HNSW graph,<br/>filter fields (tenant/acl/source)<br/>(Qdrant / Milvus / pgvector)")]
    end

    A1 -. "re-parse on better parser/OCR" .-> A3
    A3 -. "re-index lexical analyzers" .-> A4
    A3 -. "re-embed on new model" .-> A5
```

| # | Artifact | Source of Truth? | Rebuildable? | What Breaks If You Skip Separating It |
| --- | --- | --- | --- | --- |
| 1 | **Original Document** | **Yes** | No (unless re-fetched from source) | Cannot re-parse when OCR/layout tooling improves or source deletes file |
| 2 | **Object Storage** | **Yes** | No | Bloats Postgres WAL/backups with multi-MB images & OCR artifacts |
| 3 | **Metadata DB** | **Yes** | Partially (from 1) | Storing chunk text *only* inside Qdrant/Pinecone makes migrations, audits, and ACL joins painful |
| 4 | **Keyword Index** | No (Derived) | **Yes** (from 3) | Losing exact SKU/error-code/acronym matching |
| 5 | **Vector Index** | No (Derived) | **Yes** (from 3) | Treating vector DB as primary DB locks you into one vendor & makes model upgrades terrifying |

### Do You Always Need 5 Separate Products?
**No!** Distinguish *logical artifacts* from *physical vendors*:
- **Up to ~1–5M chunks**: PostgreSQL + `pgvector` (vectors) + `tsvector`/ParadeDB (keyword) + relational tables (metadata) + S3/MinIO (docs & objects) = **just 2 infra services** (Postgres + S3) while preserving all 5 logical boundaries cleanly!
- **Beyond ~5–10M chunks or tight filtered-ANN latency**: Peel **Keyword** → OpenSearch/Elasticsearch and **Vector** → Qdrant/Milvus/OpenSearch k-NN behind your repository interfaces. Treat these thresholds as triggers for measurement, not as automatic architectural migration points.
