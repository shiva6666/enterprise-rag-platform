# ADR-0004: Default Chunking Strategy

- **Status**: Accepted
- **Date**: 2026-12-24
- **Owners**: Platform Team (Staff Lead)
- **Diagram Reference**: Diagram 1/3, Section D

## Context
Chunking is the single highest-leverage retrieval quality decision. Naive fixed-size slicing cuts sentences, tables, and policy exceptions in half, and strips section headers so orphan sentences lose context (e.g., *"It applies only to managers."*).

## Options Considered
1. **Heading / structure-aware chunking with contextual prefixing (chosen baseline)**: Splits along parsed AST boundaries (`H1`/`H2`/`H3`, paragraphs, lists), keeps tables/code atomic, falls back to recursive splitting when a section exceeds the token budget.
2. **Fixed-size token windows + overlap**: Trivial to implement, ignores document structure and breaks tables mid-row.
3. **Semantic chunking (sentence-embedding similarity dips)**: Strong on unformatted transcripts, but adds ingest latency/cost and threshold tuning sensitivity with marginal lift over good structure-aware splitting on enterprise docs.

## Decision
Use **Heading / Structure-Aware Chunking** as the baseline strategy:
- **Target chunk size**: `300–450` tokens, counted strictly with the **active embedding model's tokenizer** (never characters).
- **Overlap**: ~10% (`30–45` tokens) across split boundaries inside a long section; `0%` across unrelated headings/FAQ pairs.
- **Contextual header prefix**: prepend `Document: <title> | Section: <breadcrumb>` to the text indexed for both embeddings and full-text search.
- **Atomic blocks**: never split mid-row inside a table or mid-block inside short code fences; split large tables (`> 600` tokens) by row group while repeating the header row on every chunk.
- **Deterministic IDs**: `chunk_id = f"{doc_id}#{version}#c{chunk_index:04d}"`.
- Add **Parent-Child** retrieval (`~150–250` token child, `~800–1200` token parent) in Phase 2 for policy/legal/RFC document classes where exceptions span neighboring paragraphs.

## Consequences & Risks
- **Positive outcomes**: Dramatically cleaner semantic boundaries, intact Markdown tables, and accurate clickable page/section citations.
- **Accepted trade-offs / failure modes**: Depends on upstream layout-aware parsing quality; poorly formatted PDFs fall back to recursive splitting (`\n\n` → `\n` → sentence → word).
- **Mitigations**: Store parsed AST JSON in S3 (`parsed_object_uri`) so chunking strategies can be re-run without re-paying OCR cost.
- **Security and tenancy invariants**: Every chunk inherits `tenant_id`, `acl`, `classification_rank`, and `doc_version` from its parent document envelope.
- **Quality and cost impact**: ~10% token overhead from overlap + contextual prefix, repaid by higher `Recall@K` and fewer wasted context slots.
- **Rollback / migration plan**: Because raw docs and parsed text live in S3, changing chunking produces a new chunking profile/version that is benchmarked on the golden eval set (labeled at doc/section span level, not brittle `chunk_id`s) before swapping live.

## Revisit Trigger
- Any document category scoring **`< 0.80 Recall@20`** on the Phase 2 Golden Eval Suite.
- Average retrieved context noise causing `Context Relevance` to drop below target.
