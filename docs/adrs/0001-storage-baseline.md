# ADR-0001: Vector, Keyword & Object Storage Baseline

- **Status**: Accepted
- **Date**: 2026-12-24
- **Owners**: Platform Team (Staff Lead)
- **Diagram Reference**: Diagram 1/3, Section F

## Context
The platform requires **5 logically distinct storage artifacts**: original documents, object storage blobs, metadata DB (system of record), keyword/full-text index, and dense vector index. Running separate production clusters for Qdrant, OpenSearch, and S3 in Phase 0–2 would spend weeks on cluster ops before retrieval quality or tenancy invariants are proven.

Additionally, `minio/minio` discontinued free pre-built public Docker Hub images, making it unsuitable for a zero-friction local S3 container.

## Options Considered
1. **Postgres 16 (`pgvector` + `tsvector`) + SeaweedFS S3 (chosen)**: Only 2 stateful storage systems locally while keeping all 5 logical artifact boundaries behind clean repository interfaces.
2. **Postgres + Qdrant + OpenSearch from Day 1**: Best peak BM25 and filtered-ANN performance immediately, but triples ops surface, introduces dual-write partial-failure complexity before ingestion retries exist, and slows local iteration.
3. **Managed Vector-Only SaaS (e.g., Pinecone) as primary store**: Fast setup, but conflating chunk text/ACL metadata with a vector DB violates the "indices are disposable" invariant and creates severe lock-in.

## Decision
Use **PostgreSQL 16 + `pgvector 0.8.5` (HNSW + iterative scans)** + **PostgreSQL `tsvector` FTS** + **SeaweedFS `4.59` (S3-compatible gateway)** for Phases 0–2, wrapped behind abstract `VectorStore`, `KeywordStore`, and `ObjectStore` interfaces.

- Logical separation remains strict: raw bytes and parsed AST/OCR JSON live in S3; document/version/chunk lineage and authoritative ACLs live in Postgres; vector and keyword search are treated strictly as derived/rebuildable.
- Production deploys map the exact same `ObjectStore` interface to managed S3/GCS/Azure Blob.

## Consequences & Risks
- **Positive outcomes**: Tiny ops footprint; ACID transactions between `documents` and `chunks` during Phases 0–2; `FORCE ROW LEVEL SECURITY` covers both metadata and MVP search tables.
- **Accepted trade-offs / failure modes**: Postgres `ts_rank_cd` is weaker than true BM25 (no corpus IDF tuning or custom dual analyzers), and filtered HNSW inside shared Postgres degrades at high cardinality.
- **Mitigations**: Keep search queries behind `VectorStore` / `KeywordStore` adapters; enable `pgvector 0.8.5` iterative HNSW scans for selective ACL filters; store deterministic `chunk_id`s so re-indexing into Qdrant/OpenSearch is mechanical.
- **Security and tenancy invariants**: All derived stores receive `tenant_id`, `acl`, and `classification_rank`; indices never hold the only copy of ACLs or chunk text.
- **Quality and cost impact**: Zero extra infra cost during early iteration; slightly lower exact-code recall ceiling until OpenSearch/ParadeDB is evaluated in Phase 2.
- **Rollback / migration plan**: Because Metadata DB + S3 are the system of record, moving to Qdrant or OpenSearch requires backfilling from `chunks` and flipping a read/write adapter — zero re-parsing.

## Revisit Trigger
- Move **Keyword** to **OpenSearch** (or ParadeDB `pg_search`) if exact-code/SKU `Recall@20` lags expectations in the Phase 2 Golden Eval Suite.
- Move **Vector** to **Qdrant / OpenSearch k-NN** when corpus exceeds **5–10M chunks** or filtered retrieval `p95 > 80ms`.
