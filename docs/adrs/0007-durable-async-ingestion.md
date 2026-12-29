# ADR-0007: Durable Asynchronous Ingestion

- **Status**: Accepted
- **Date**: 2026-12-30
- **Owners**: Platform Team (Staff Lead)
- **Diagram Reference**: Diagram 1/3, Sections A, B & F

## Context
Parsing and embedding can take longer than an upload request and must survive API or worker restarts. The upload must return promptly, while recording the document version and its work item together so a persisted document is not silently left unqueued. Phase 1 also needs concurrent workers without introducing another broker to operate.

## Options Considered
1. **PostgreSQL `ingestion_jobs` queue with `FOR UPDATE SKIP LOCKED` (chosen)**: Reuses the system-of-record database, supports transactional enqueueing with document metadata, and permits multiple consumers.
2. **Synchronous parsing and indexing in the upload request**: Simple initially, but ties request latency to parsing/model calls and loses in-flight work on process failure.
3. **Kafka, RabbitMQ, or Temporal from Day 1**: Stronger throughput or workflow features, but adds infrastructure and operational complexity before the single-database queue is a bottleneck.

## Decision
Return `202 Accepted` after validating the upload, writing its raw object, and atomically persisting its document, version, and `QUEUED` job in PostgreSQL. Use a tenant-scoped idempotency key derived from document ID, version, and content hash. Workers claim due jobs in a short transaction with `FOR UPDATE SKIP LOCKED`, process outside that claim transaction, and persist success or retry/failure state separately. Phase 1 retries up to three attempts with a delay before moving a job to `DLQ`.

The object-store write precedes the database transaction; the database transaction makes metadata and enqueueing atomic, but cannot make the object-store write atomic with PostgreSQL.

## Consequences & Risks
- **Positive outcomes**: Upload latency is independent of parsing and embedding; jobs remain recoverable after worker restarts; multiple workers can consume concurrently.
- **Accepted trade-offs / failure modes**: PostgreSQL polling and row locks are not a high-volume broker. A failure after object write but before the database commit can leave an orphaned object.
- **Mitigations**: Keep claim transactions short; use idempotent document/version keys; monitor retry and dead-letter counts; add reconciliation/cleanup for orphaned objects as operational needs grow.
- **Security and tenancy invariants**: Jobs are tenant-scoped and claimed with tenant context; the worker uses the least-privilege application role and never processes a job without its tenant scope.
- **Quality and cost impact**: Adds polling latency and database load, while avoiding a separately operated broker for the MVP.
- **Rollback / migration plan**: Preserve the job payload and idempotency semantics behind the worker boundary. A broker can be introduced with a transactional outbox/relay without changing document identity or pipeline contracts.

## Revisit Trigger
- Sustained ingestion above **100,000 documents/day**, meaningful PostgreSQL queue-lock contention, or workflows requiring multi-step orchestration and scheduling.
