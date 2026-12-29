# ADR-0008: Upload Validation and Source Artifact Retention

- **Status**: Accepted
- **Date**: 2026-12-30
- **Owners**: Platform Team (Staff Lead)
- **Diagram Reference**: Diagram 1/3, Sections B, C, D & F

## Context
Uploaded files are untrusted input and may be mislabeled, oversized, malformed, or crafted to consume excessive resources during archive extraction. Parsing and chunking will evolve; retaining only indexed chunks would make reprocessing dependent on users uploading the original files again.

## Options Considered
1. **Validate uploads and retain both raw and parsed artifacts in S3-compatible object storage (chosen)**: Establishes a file boundary before parsing and supports later reprocessing without another upload.
2. **Trust the filename and browser-provided MIME type**: Easy to implement, but both are client-controlled and do not establish the file's actual format.
3. **Parse directly into chunks and discard source/intermediate artifacts**: Saves object storage, but makes parser fixes and chunking changes require reacquiring source files.

## Decision
Validate supported extensions against file content before persistence and repeat validation in the ingestion pipeline. Phase 1 accepts PDF, DOCX, Markdown, plain text, and HTML files up to **25 MiB**. Validation rejects empty or invalid UTF-8 text files, executable signatures, format/extension mismatches, malformed DOCX archives, and DOCX archives exceeding the configured entry-count, expanded-size, or compression-ratio limits.

Persist original bytes and parsed normalized JSON as separate objects. Normalize extracted text to Unicode NFC before chunking; keep source bytes as the immutable reprocessing input. PostgreSQL retains authoritative document/version metadata and object URIs; chunks and embeddings remain derived artifacts.

## Consequences & Risks
- **Positive outcomes**: Invalid files are rejected before indexing; parsing/chunking can be rerun from retained artifacts; object storage remains separate from the metadata system of record.
- **Accepted trade-offs / failure modes**: Retaining source and parsed content increases storage and requires a retention/deletion policy. Format checks reduce risk but do not replace malware scanning or sandboxed parsers.
- **Mitigations**: Keep upload limits and archive safety checks explicit; apply tenant-scoped access controls to objects; propagate deletion and retention policies to raw and parsed objects.
- **Security and tenancy invariants**: Never trust client MIME claims; validate again at the worker boundary; object keys and metadata are tenant-scoped; source contents are untrusted evidence during generation.
- **Quality and cost impact**: Additional object storage cost is exchanged for reproducibility and avoiding repeated upload/OCR work.
- **Rollback / migration plan**: A parser or chunking change can read retained raw/parsed artifacts and write a new derived version. If retention must change, enforce it through a documented lifecycle and deletion workflow rather than silently dropping the system of record.

## Revisit Trigger
- A production requirement for OCR, additional file formats, malware scanning, or a compliance retention/deletion policy that changes which source artifacts may be retained.
