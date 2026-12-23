# ADR-0003: Hybrid Score Fusion Algorithm

- **Status**: Accepted
- **Date**: 2026-12-24
- **Owners**: Platform Team (Staff Lead)
- **Diagram Reference**: Diagram 2/3, Sections D & E

## Context
Online retrieval runs two heterogeneous branches in parallel:
- **Dense vector branch** (cosine similarity bounded in `[-1, 1]`, typically clustered around `0.55–0.88`).
- **Sparse keyword branch** (BM25 / `ts_rank_cd`, unbounded `[0, ∞)` and heavily dependent on corpus stats and query term rarity).

Adding raw scores allows one branch (usually rare-term BM25 spikes) to dominate and suppress semantic matches.

## Options Considered
1. **Reciprocal Rank Fusion — RRF, `k = 60` (chosen default)**: Rank-only formula $\text{score}(d) = \sum_{b} \frac{1}{k + \text{rank}_b(d)}$. Zero calibration needed.
2. **Weighted min-max / z-score fusion**: Normalizes branch scores to `[0, 1]` and computes $\alpha \cdot s_{\text{dense}} + (1 - \alpha) \cdot s_{\text{sparse}}$. Retains magnitude signal, but min-max artificially inflates garbage results when an entire branch has weak scores.
3. **DBSF (Distribution-Based Score Fusion) / Learned fusion**: Better magnitude handling than min-max, but adds complexity and requires golden eval data to calibrate safely.

## Decision
Default to **Reciprocal Rank Fusion (RRF)** with `k = 60` to merge the top-50 dense and top-50 sparse candidate lists down to ~40 unique `chunk_id`s before cross-encoder reranking.

- Keep a `WeightedFusion` implementation behind a feature flag inside `rag-api` / `rag-evals` for controlled A/B benchmarking in Phase 2.
- Deduplicate strictly by `chunk_id` (and by `parent_chunk_id` when parent-child expansion is enabled).

## Consequences & Risks
- **Positive outcomes**: Immune to unbounded BM25 spikes; zero score calibration drift across embedding models or tenants; naturally rewards consensus hits appearing in both branches.
- **Accepted trade-offs / failure modes**: Discards confidence magnitude (a `#1` exact-code match with `BM25 = 42.0` gets the same rank credit as a weak `#1` hit with `BM25 = 1.1`).
- **Mitigations**: Downstream cross-encoder reranker (Phase 2) reads `(query, chunk)` jointly and restores fine-grained relevance ordering and confidence thresholding.
- **Security and tenancy invariants**: Fusion operates *only* on candidates already pre-filtered by `tenant_id`, `acl`, and `classification_rank`.
- **Quality and cost impact**: Compute cost is `< 5ms` pure CPU; zero extra model calls.
- **Rollback / migration plan**: Toggle fusion strategy flag via config after passing CI eval gate; no re-indexing required.

## Revisit Trigger
- Re-evaluate once the Phase 2 Golden Eval Suite (100+ queries across exact-code, paraphrase, and multi-hop slices) is live. Switch away from RRF `k=60` **only** if a tuned `k` or weighted/DBSF fusion achieves **≥ +3% `NDCG@10` lift** without regressing any query slice.
