# ADR-0010: Deterministic Local Model Providers for Phase 1

- **Status**: Accepted
- **Date**: 2026-12-30
- **Owners**: Platform Team (Staff Lead)
- **Diagram Reference**: Diagram 1/3, Section E; Diagram 2/3, Sections D, G & I

## Context
The Phase 1 exit gate must verify ingestion, retrieval, tenant/ACL enforcement, citations, and streaming without network access, external credentials, per-call cost, or nondeterministic provider behavior. Those system properties should be testable independently of model quality.

## Options Considered
1. **Deterministic local embedding and extractive providers behind the same interfaces (chosen)**: Enables repeatable, zero-key end-to-end testing and a runnable local demonstration.
2. **Require hosted embedding and LLM credentials for all use**: Exercises production-like models but makes development and CI network-dependent and obscures platform failures with provider failures.
3. **Mock model responses directly in API and pipeline tests**: Fast for isolated units, but does not exercise the real embedding, retrieval, prompt, and stream path end to end.

## Decision
When provider endpoints are not configured, use a deterministic, signed-feature-hash embedding provider that emits **1024-dimensional L2-normalized** vectors and a local extractive synthesizer that selects sentences from the supplied evidence and cites their provided markers. Keep both behind the same embedding and LLM interfaces used by configured providers. External provider calls remain subject to ADR-0006.

These local providers establish repeatability and exercise system behavior; they are not a semantic-quality baseline and must not be used to claim production answer quality.

## Consequences & Risks
- **Positive outcomes**: Phase 1 can run offline with no API keys; tests are repeatable and can isolate platform correctness from provider quality.
- **Accepted trade-offs / failure modes**: Hash features and extractive sentence selection are not substitutes for semantic embedding or generative synthesis; local quality may not represent a production model.
- **Mitigations**: Stamp embedding model/version/dimension on indexed records and assert model/index compatibility; evaluate production providers against a curated quality set before deployment.
- **Security and tenancy invariants**: Local providers do not bypass tenant/ACL filtering or evidence authorization; external calls remain centrally gated.
- **Quality and cost impact**: No model API cost or data egress for local runs, in exchange for intentionally limited relevance and answer quality.
- **Rollback / migration plan**: Configure compatible provider endpoints without changing the service contracts; rebuild vectors when the active embedding model changes.

## Revisit Trigger
- Before using model-quality metrics to make release decisions, or when Phase 2 evaluation begins comparing production embedding and synthesis providers.
