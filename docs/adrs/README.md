# Architecture Decision Records (ADRs)

Accepted project decisions live here. Create new ADRs from [`docs/templates/adr-template.md`](../templates/adr-template.md).

| ADR | Decision | Status | Date | Primary Revisit Trigger |
| --- | --- | --- | --- | --- |
| [ADR-0001](0001-storage-baseline.md) | Postgres 16 (`pgvector` + `tsvector`) + SeaweedFS S3 baseline | Accepted | 2026-12-24 | `>5–10M` chunks, `p95 > 80ms`, or BM25 recall gap in Phase 2 evals |
| [ADR-0002](0002-tenant-isolation-model.md) | Shared index + `TenantContext` + `FORCE RLS` (`rag_app`) | Accepted | 2026-12-24 | Regulated tenant requiring dedicated CMK/VPC or filtered-ANN drop |
| [ADR-0003](0003-hybrid-fusion-algorithm.md) | Reciprocal Rank Fusion (RRF, `k = 60`) default | Accepted | 2026-12-24 | Weighted/DBSF beats RRF by `≥ +3% NDCG@10` on golden set |
| [ADR-0004](0004-chunking-baseline.md) | Heading/structure-aware chunking (`300–450` tok, 10% overlap, prefix) | Accepted | 2026-12-24 | Any doc category scores `< 0.80 Recall@20` |
| [ADR-0005](0005-embedding-model-and-dimension.md) | `1024`-dim L2-normalized cosine embeddings + blue/green alias swap | Accepted | 2026-12-24 | Alt model/dim yields `≥ +3%` eval lift justifying RAM & re-index |
| [ADR-0006](0006-llm-egress-policy.md) | Deny-by-default LLM/embedding gateway with classification routing | Accepted | 2026-12-24 | New region/provider/sub-processor or air-gapped deployment |
| [ADR-0007](0007-durable-async-ingestion.md) | Tenant-scoped PostgreSQL ingestion queue with idempotent jobs | Accepted | 2026-12-30 | `>100k` docs/day, queue contention, or orchestration needs |
| [ADR-0008](0008-upload-validation-and-artifact-retention.md) | Validate uploads and retain raw + parsed source artifacts | Accepted | 2026-12-30 | OCR, new formats, or retention/compliance requirements |
| [ADR-0009](0009-streamed-answer-and-citation-contract.md) | Provisional SSE tokens; validated answer/citations are authoritative | Accepted | 2026-12-30 | Regulated workflow requires validation before any token is shown |
| [ADR-0010](0010-deterministic-local-model-providers.md) | Offline deterministic embeddings + extractive local synthesis | Accepted | 2026-12-30 | Production model-quality evaluation or provider selection |
| [ADR-0011](0011-development-jwt-authentication-boundary.md) | Dev-only HS256 JWTs map verified claims to `TenantContext` | Accepted | 2026-12-30 | Before production; replace with OIDC/JWKS |
