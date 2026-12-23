# ADR-0002: Default Multi-Tenant Isolation Model

- **Status**: Accepted
- **Date**: 2026-12-24
- **Owners**: Platform Team (Staff Lead)
- **Diagram Reference**: Diagram 3/3, Sections A & B; Diagram 2/3, Section C

## Context
The platform is multi-tenant from Day 1, and a single cross-tenant leak (via missing SQL `WHERE`, missing vector filter, cache collision, or pooled connection bleed) is catastrophic. At the same time, provisioning dedicated DBs and clusters for every small tenant in Phases 0–2 creates unnecessary operational sprawl.

## Options Considered
1. **Shared index + enforced filter + RLS (chosen baseline)**: Lowest cost and simplest ops, paired with structural enforcement across app and database layers.
2. **Namespace / collection per tenant (Bridge)**: Clean logical partition and fast tenant deletion (`DROP COLLECTION`), reduces filtered-ANN and BM25 IDF cross-tenant pollution; adds shard/collection management overhead.
3. **Dedicated index / DB per tenant (Silo)**: Strongest physical isolation, BYOK KMS, and residency guarantees; highest infra and ops cost.

## Decision
Default to **Shared Index + Enforced Filter (`isolation_tier = 'shared'`)** with **three mandatory defense layers**:
1. **Application layer**: every tenant-table repository function requires a non-empty, immutable `TenantContext` constructed solely from verified auth claims.
2. **Database layer**: PostgreSQL `FORCE ROW LEVEL SECURITY` with `USING` + `WITH CHECK` policies on all tenant tables, including `tenants`, `sources`, `documents`, `document_versions`, `chunks`, `ingestion_jobs`, and `audit_events`. Runtime services connect exclusively as non-superuser `rag_app` (`NOSUPERUSER`, `NOBYPASSRLS`) and set tenant scope via transaction-local `SELECT set_config('app.current_tenant_id', $1, true)`.
3. **Retrieval layer**: pre-filter pushdown (`tenant_id`, `acl`, `classification_rank`, active/current version) into *both* dense and sparse branches, plus authoritative DB ACL re-check before prompt assembly.

Hide storage routing behind a `TenantStorageRouter` abstraction so `namespace` and `dedicated` tiers plug in later without modifying business logic.

## Consequences & Risks
- **Positive outcomes**: Lowest baseline cost; impossible to silently forget `tenant_id` without failing both type checks and DB RLS.
- **Accepted trade-offs / failure modes**: Noisy-neighbor load, shared BM25 corpus statistics (`IDF`, `avgdl`), and harder GDPR/offboarding deletes compared to dropping a tenant index.
- **Mitigations**: Per-tenant rate limits and ingestion concurrency caps; tenant- + ACL-scoped cache keys (`tenant_id`, `hash(principals)`, `index_version`); automated cross-tenant pen-test suite in Phase 4.
- **Security and tenancy invariants**: Tenant boundary holds across all 6 surfaces: ingestion queues, DB/indices, caches, retrieval filters, logs/traces, and backups/exports. Note: namespace/collection separation *never* replaces document-level ACLs inside a tenant.
- **Quality and cost impact**: Best resource pooling for early tenants; watch filtered-HNSW recall for tenants owning `< 1%` of corpus.
- **Rollback / migration plan**: Migrate a single tenant to `namespace` or `dedicated` by backfilling its rows/chunks from the system of record, updating `tenants.isolation_tier`, and flipping `TenantStorageRouter`.

## Revisit Trigger
- First regulated enterprise customer requiring dedicated CMK, VPC/region residency, or contractual physical isolation.
- Filtered HNSW recall drop (`> 2%` loss) or BM25 cross-tenant IDF distortion measured on the Golden Eval Suite.
- Tenant count or deletion SLA where row-level GDPR purge becomes slower than dropping a partition/collection.
