# ADR-0005: Embedding Model & Vector Dimension Baseline

- **Status**: Accepted
- **Date**: 2026-12-24
- **Owners**: Platform Team (Staff Lead)
- **Diagram Reference**: Diagram 1/3, Section E; Diagram 2/3, Section D

## Context
Every vector index schema (`embedding vector(N)` in Postgres `pgvector`, Qdrant collection `size`, HNSW RAM sizing) locks in a fixed dimensionality `N`. Mixing vectors from two different models or dimensions inside the same index produces meaningless cosine similarities. We need a pragmatic default dimension now that balances retrieval quality, memory footprint, and vendor flexibility (hosted API *or* self-hosted VPC model).

## Options Considered
1. **`1024` dimensions (chosen default)**: Supported natively by top open-weight and hosted models (`BGE-M3` / `bge-large`, `Cohere embed-v4`, `Voyage 3.5`, and OpenAI `text-embedding-3-large` truncated via Matryoshka/MRL). Half to one-third the RAM/storage of `1536`/`3072` (~4.1 GB float32 per 1M chunks vs ~6.1 GB for `1536` and ~12.3 GB for `3072`).
2. **`1536` dimensions**: Default output size of `text-embedding-3-small`; slightly locks schema assumptions to OpenAI-sized outputs and uses 50% more HNSW RAM with minimal quality gain over strong `1024-d` models.
3. **`768` dimensions**: Cheapest RAM footprint, but caps headroom for nuanced multi-lingual or technical enterprise corpora.

## Decision
Standardize Phase 0–2 schema on **`1024`-dimensional, L2-normalized vectors** using **cosine similarity** (equivalent to dot product on unit vectors).

- **Model abstraction**: route all calls through an `EmbeddingClient` interface with separate `embed_documents(texts)` and `embed_query(text)` methods so **asymmetric query/document prefixes** (required by E5/BGE/Cohere/Voyage families) are never mixed up silently.
- **Hard coupling check**: stamp `embedding_model`, `embedding_version`, and `embedding_dim` on every chunk/index record. API startup asserts the active query model matches the live index metadata — fail fast rather than returning silently degraded results.
- **Explicit token guard**: split or reject inputs exceeding the model's `max_seq_len` instead of allowing silent tail truncation.
- **Cost saver**: key an embedding cache by `sha256(tenant_id, model_name, model_version, dim, normalized_text)` so unchanged chunks reuse vectors across document updates and retries.

## Consequences & Risks
- **Positive outcomes**: Matches `docs/templates/schemas.md` (`vector(1024)`); seamless switch between hosted APIs and self-hosted `BGE-M3` for zero-egress enterprise tenants; 33% less HNSW memory than `1536-d`.
- **Accepted trade-offs / failure modes**: Changing embedding model or dimension later requires full backfill into a new index (`chunks_emb_v2`).
- **Mitigations**: Zero-downtime **blue/green index alias swap** rehearsed in Phase 3 (create new index → dual-write + backfill from Metadata DB chunk text → pass golden evals → flip alias atomically → retain old index for fast rollback).
- **Security and tenancy invariants**: For `allow_external_llm = false` / `RESTRICTED` tenants, embedding requests obey the same egress policy as LLM calls (route strictly to self-hosted VPC models or pinned zero-retention endpoints).
- **Quality and cost impact**: At 1M chunks, `1024-d` float32 is ~4.1 GB (~1 GB with `int8` quantization); batch 64–256 chunks per request with jittered backoff.
- **Rollback / migration plan**: Keep previous index alias target intact until post-cutover metrics stabilize; rollback is an atomic alias flip.

## Revisit Trigger
- Golden Eval Suite (`Recall@20` / `NDCG@10`) demonstrates a competing model/dimension (e.g., `1536`/`3072` or domain-tuned model) yields **≥ +3% lift** justifying RAM/migration cost.
- Memory pressure exceeds budget (evaluate `int8` scalar quantization or binary + rescore before changing dimensions).
