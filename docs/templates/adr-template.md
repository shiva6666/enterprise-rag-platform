# Architecture Decision Records (ADRs) — Template & Starter Pack

> Record high-leverage RAG decisions before implementation. Capture the context, evidence, trade-offs, and revisit trigger so future maintainers can understand why the decision was made.

---

## Blank ADR Template

```markdown
# ADR-XXXX: <Short Decision Title>

- **Status**: Proposed | Accepted | Superseded by ADR-YYYY
- **Date**: YYYY-MM-DD
- **Owners**: <Name>
- **Diagram Reference**: Diagram <1|2|3>, Section <X>

## Context
What problem, constraint, or scale requirement forces a decision now?

## Options Considered
1. **Option A**: ... (pros / cons)
2. **Option B**: ... (pros / cons)
3. **Option C**: ... (pros / cons)

## Decision
What are we choosing right now, and why?

## Consequences & Risks
- Positive outcomes
- Accepted trade-offs / failure modes
- Mitigations
- Security and tenancy invariants
- Quality and cost impact
- Rollback / migration plan

## Revisit Trigger
State the observable event or measurable threshold that should reopen this ADR (e.g., `p95 > 80ms`, `chunks > 5M`, or a new compliance requirement).
```

---

## Starter ADRs (Suggested Baselines for Phase 0)

These are examples, not evidence that a team has adopted the decisions. Review the assumptions, replace the context with project-specific constraints and measurements, and record ownership before treating an ADR as accepted.

### ADR-0001: Vector & Keyword Storage Baseline
- **Status**: Accepted (Phase 0–2 baseline)
- **Context**: Need all 5 logical storage artifacts without burning 3 weeks operating Kubernetes clusters for OpenSearch + Qdrant before proving retrieval quality.
- **Decision**: Start with **PostgreSQL 16 + `pgvector` (HNSW)** + **Postgres `tsvector` FTS** + **MinIO/S3**, behind `VectorStore` and `KeywordStore` interfaces.
- **Consequences**: Minimal ops overhead; ACID transactions between `documents` and `chunks`; RLS tenant backstop. Trade-off: `ts_rank_cd` is weaker than true BM25, and filtered HNSW degrades at huge scale.
- **Revisit Trigger**: Move Keyword → **OpenSearch** if exact-code `Recall@20` trails expectations in Phase 2 evals; move Vector → **Qdrant / OpenSearch k-NN** when corpus exceeds **5–10M chunks** or filtered retrieval p95 exceeds **80ms**.

---

### ADR-0002: Default Multi-Tenant Isolation Model
- **Status**: Accepted
- **Context**: Supporting multi-tenant SaaS from Day 1 while avoiding premature cluster-per-tenant sprawl.
- **Decision**: Implement a **Shared Index + Enforced Filter** baseline backed by (1) mandatory `TenantContext` repository wrapper, (2) Postgres RLS, and (3) pre-filter pushdown into both retrieval branches. Design the `TenantStorageRouter` abstraction so Business/Regulated tiers can route to dedicated **namespaces/collections** or **dedicated DB/clusters** without changing business logic.
- **Revisit Trigger**: First regulated enterprise customer requiring dedicated CMK, VPC residency, or contractual physical isolation.

---

### ADR-0003: Hybrid Score Fusion Algorithm
- **Status**: Accepted
- **Context**: Dense cosine similarity (`[-1, 1]`) and sparse BM25 (`[0, ∞)`) are mathematically incomparable.
- **Decision**: Default to **Reciprocal Rank Fusion (RRF)** with `k = 60` (`score = Σ 1 / (60 + rank_i)`). Keep weighted min-max fusion behind an eval feature flag.
- **Consequences**: Zero score calibration bugs; immune to extreme BM25 spikes; rewards cross-branch consensus.
- **Revisit Trigger**: Re-evaluate only after the Phase 2 Golden Eval Suite (100+ queries) is running — switch only if weighted/DBSF fusion delivers ≥ +3% `NDCG@10` lift cleanly across all query slices.

---

### ADR-0004: Default Chunking Strategy
- **Status**: Accepted
- **Context**: Naive fixed-size slicing breaks tables, policy exceptions, and section context.
- **Decision**: Default to **Heading / Structure-Aware Chunking** (target `300–450` tokens, ~10% overlap, atomic tables/code blocks, repeated headers on split tables) with **contextual prefixing** (`Document: <title> | Section: <breadcrumb>`). Add **Parent-Child** expansion in Phase 2 for policy/contract doc types.
- **Revisit Trigger**: Any document category scoring `< 0.80 Recall@20` on the Golden Eval Suite.

---

### ADR-0005: Third-Party LLM Egress Policy
- **Status**: Accepted
- **Context**: Enterprise tenants restrict sending `CONFIDENTIAL`/`RESTRICTED` documents to external consumer LLM APIs.
- **Decision**: Enforce egress controls centrally inside the **LLM Gateway**:
  - `allow_external_llm = false` tenants route strictly to self-hosted VPC models or contracted zero-retention private endpoints in pinned regions.
  - `CONFIDENTIAL`/`RESTRICTED` data may leave the trust boundary only when tenant policy explicitly permits the selected private endpoint; apply required redaction and audit controls first.
  - Verify contractual retention, training, and regional-processing terms for every approved external provider. Redaction alone does not authorize egress.
- **Revisit Trigger**: New region deployment or addition of any new model provider/sub-processor.
