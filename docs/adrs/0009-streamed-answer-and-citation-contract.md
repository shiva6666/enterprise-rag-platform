# ADR-0009: Streamed Answers and Citation Validation

- **Status**: Accepted
- **Date**: 2026-12-30
- **Owners**: Platform Team (Staff Lead)
- **Diagram Reference**: Diagram 2/3, Sections C, F, G, H & I

## Context
Users need responsive answers, but model output may contain citations that were never supplied or claims unsupported by retrieved evidence. Buffering every response until generation completes increases perceived latency; trusting streamed output as final can expose invalid citation markers.

## Options Considered
1. **Stream provisional tokens, then send an authoritative validated answer and citation event (chosen)**: Preserves streaming UX while making the citation map the source of truth for final UI rendering.
2. **Buffer the complete answer before sending it**: Allows validation before any text is shown, but delays the first visible response.
3. **Stream tokens and trust model-generated citations**: Lowest latency, but allows fabricated or unresolvable citation markers to be presented as valid.

## Decision
Build a bounded evidence block only from retrieved chunks that pass an authoritative ACL and active-version re-check. Escape evidence delimiters and instruct the model to treat evidence as untrusted input. Stream output over Server-Sent Events using `meta`, `token`, `citations`, and `done` events. After generation, validate each `[S#]` against the request's citation map, strip unknown markers, and include the cleaned `validated_answer` and valid citation records in the final `citations` event.

Streamed `token` deltas are provisional. Clients must use `validated_answer` from `citations` as the final displayed answer and render citation controls only for returned citation records. A valid marker proves that a source was in the evidence package; it does not prove that the cited claim faithfully represents that source.

## Consequences & Risks
- **Positive outcomes**: Low time-to-first-token with an explicit, deterministic final citation contract; nonexistent citations cannot become clickable sources.
- **Accepted trade-offs / failure modes**: Provisional text can appear before invalid markers are stripped; citation validation does not detect unsupported factual claims or prompt injection by itself.
- **Mitigations**: Finalize the answer from the validated event; treat evidence as untrusted; enforce ACL checks before prompt construction; add faithfulness and safety checks as evaluation and governance capabilities mature.
- **Security and tenancy invariants**: Citation maps contain only authorized, current-version chunks; audit metadata records resource identifiers rather than restricted source text.
- **Quality and cost impact**: Avoids full-response buffering; requires clients to handle the event sequence and replace provisional text with the validated result.
- **Rollback / migration plan**: A stricter deployment can buffer sentences or the full answer before release without changing the citation-map validation contract or citation record schema.

## Revisit Trigger
- Any regulated workflow requiring that no unvalidated token be shown to a user, or the addition of output validation that must run before content is released.
