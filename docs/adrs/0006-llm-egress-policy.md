# ADR-0006: Third-Party LLM & Embedding Egress Policy

- **Status**: Accepted
- **Date**: 2026-12-24
- **Owners**: Platform Team (Staff Lead)
- **Diagram Reference**: Diagram 3/3, Sections C & D

## Context
Enterprise customers routinely prohibit sending `CONFIDENTIAL` or `RESTRICTED` documents (or unredacted PII) to external consumer LLM or embedding APIs. Scattering SDK calls (`openai.chat...`) across routes and workers makes policy enforcement, auditing, and data residency impossible to guarantee.

## Options Considered
1. **Centralized LLM Gateway with deny-by-default egress (chosen)**: Single egress choke point enforcing tenant policy, classification routing, PII redaction, region pinning, and audit logging.
2. **Per-route SDK calls with env-var toggles**: Fastest to hack together, guarantees silent policy bypass the moment a new endpoint or background worker is added.
3. **Self-hosted models exclusively for all tenants**: Simplest compliance posture, but raises GPU burn and slows Phase 1 iteration before revenue justifies dedicated inference clusters.

## Decision
Enforce **all external model egress** exclusively inside a single **LLM/Embedding Gateway** (`allow_external_llm` defaults to `false` on `tenants` table in Postgres):

1. **Classification-based routing**:
   - `PUBLIC` / `INTERNAL`: approved external providers allowed **only** when `tenant.allow_external_llm = true` and provider has contractual zero-retention / no-training attestation in the tenant's pinned `data_region`.
   - `CONFIDENTIAL` / `RESTRICTED`: routed strictly to self-hosted VPC endpoints or contracted private zero-retention cloud endpoints (e.g., Bedrock / Azure OpenAI / Vertex in pinned region).
2. **Pre-egress PII redaction**: detect and mask/tokenize PII (emails, SSNs, IBANs, payment cards) before crossing the trust boundary when policy requires.
3. **Fail-closed behavior**: missing, unknown, or conflicting tenant classification metadata **blocks external egress** (`EGRESS_BLOCK` event written to `audit_events`).
4. **Hard kill switch**: `tenants.allow_external_llm = false` guarantees zero retrieved chunk text ever leaves the VPC boundary.

## Consequences & Risks
- **Positive outcomes**: One auditable trust boundary; clean SOC 2 / ISO 27001 evidence; prevents accidental data exfiltration from new features or prompt-injected tool calls.
- **Accepted trade-offs / failure modes**: Slight latency overhead (+5–20ms) for policy evaluation and PII scanning; local dev/testing must explicitly opt in a synthetic test tenant (`allow_external_llm = true`) when calling hosted APIs.
- **Mitigations**: Keep gateway stateless and low-overhead; cache compiled tenant egress policy briefly (invalidated on tenant config change).
- **Security and tenancy invariants**: Audit logs record `tenant_id`, `actor_user_id`, `trace_id`, `doc_id`s, `decision`, provider/region — **never** raw restricted chunk text.
- **Quality and cost impact**: Enables future model tiering (small cheap model for query rewrite/classification, stronger model for synthesis) inside one place.
- **Rollback / migration plan**: Route-level circuit breakers fail over only to secondary endpoints that satisfy the **same** tenant egress and residency policy — never silently downgrade to an unapproved provider.

## Revisit Trigger
- Onboarding a new cloud region, sub-processor, or model provider.
- First customer requiring contractual Bring-Your-Own-Key (BYOK) or air-gapped on-prem inference.
