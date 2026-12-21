# 01 — Connectors, Ingestion Orchestration, Idempotency & Freshness

> **Diagrams Covered**: Diagram 1/3 (Sections A, B, G, H) · Diagram 3/3 (Section E).
>
> **Core Engineering Problem**: Enterprise source systems are messy, eventually consistent, rate-limited, and constantly mutating content *and* permissions. How do you ingest millions of items reliably without duplicates, stale ghosts, permission leaks, or unsearchable update windows?

---

## 1. Enterprise Data Sources & Why They Are Hard

Every source system is the **source of truth** for three distinct things: **bytes**, **versions**, and **permissions** (ACLs, groups, sharing links).

| Category | Examples | Primary Quirks & Gotchas |
| --- | --- | --- |
| **File & Doc Repos** | PDF, DOCX, PPTX, XLSX, TXT/MD, HTML, scans | Mixed native text + scanned pages; embedded images/tables; massive binaries; nested folder ACL inheritance |
| **Enterprise Apps** | SharePoint, Google Drive, Confluence, Notion, CRM/ERP, DBs | Opaque `delta` cursors; strict API throttling (`429 Retry-After`); link-based sharing; dynamic space/page inheritance |
| **Communication & Collab** | Email, Slack, MS Teams, chat archives | Thread reconstruction matters (a single message is meaningless without its parent thread); attachments inside messages; high churn |
| **External Sources** | Public websites, partner APIs, 3rd-party KB feeds | Bot protection, dynamic JS rendering, unstable URLs, boilerplate nav/cookie chrome, licensing/retention terms |

**Staff Takeaway**: Treat connectors as **anti-corruption layers**. Downstream stages (`parse → chunk → embed → index`) must *never* know whether a document came from SharePoint Graph API, Confluence REST, or an S3 drop bucket.

---

## 2. Connector + Ingestion Layer Architecture

```mermaid
flowchart LR
    subgraph EXT["External Source System (Outside Trust Boundary)"]
        SRC["SharePoint / Drive / Confluence"]
    end

    subgraph CONN["Connector & Ingestion Layer"]
        SC["Source Connector<br/>(OAuth / Service Acct · Vault Secrets<br/>· Paging · Throttling · Read-Only Scope)"]
        WH["Webhook / Change Feed<br/>(Push changed items)"]
        DD["Document Discovery<br/>(Diff vs cursor: new/mod/del/ACL)"]
        API["Ingestion API<br/>(Register doc_id + version<br/>· Idempotency key)"]
        Q[("Message Queue<br/>Kafka / SQS / RabbitMQ")]
        W["Stateless Processing Workers<br/>(Scale on queue depth<br/>1 job = doc_id + version)"]
    end

    SRC -- "Scheduled incremental (cursor)<br/>+ Full backfill" --> SC
    SRC -- "Push events" --> WH
    SC --> DD
    WH --> DD
    DD --> API
    API --> Q
    Q --> W
```

### The Four Synchronization Modes (and When to Use Each)

| Mode | Mechanism | Freshness Lag | API Cost | Blind Spot / Gotcha |
| --- | --- | --- | --- | --- |
| **1. Scheduled Incremental Sync** | Persist opaque cursor/watermark (`deltaToken`, `updated_after`) per `(tenant_id, source_id)` | Minutes (e.g., 5–60 min) | Low | Missed deletes if source API only emits updates; silent clock skew |
| **2. Event-Driven (Webhooks / Change Feeds)** | Source pushes `created`/`updated`/`deleted`/`acl_changed` events | Seconds | Very low | Webhook delivery is *at-least-once* & unreliable; subscriptions expire (must renew!) |
| **3. CDC (Change Data Capture)** | Read DB WAL / Debezium stream for internal databases/ERPs | Sub-second to seconds | Minimal | Requires schema governance; must still handle initial snapshot backfill |
| **4. Full Reindex / Reconciliation** | Full listing scan comparing `(source_id, version, acl_hash)` vs DB & indices | Hours to days | High | Expensive — run off-peak for drift repair, missed deletes, or embedding model swaps |

> **Production Pattern**: Combine **Webhooks (fast path)** + **Incremental Cursor Poll (reliability net)** + **Periodic Full Reconciliation (drift healer)**. Never trust webhooks alone in enterprise SaaS integrations.

### Crucial Connector Implementation Details
- **Read-only least-privilege scopes**: Never request write scopes. Connectors sit directly on the trust boundary.
- **Secrets from a vault**: Store OAuth refresh tokens / service account keys in KMS/Vault/Secrets Manager with rotation — never in the connector config JSON column in Postgres.
- **Cursor commit ordering**: Commit the new sync cursor **only after** all discovered items from that page are durably enqueued (or registered in the metadata DB). Otherwise a crash silently skips docs permanently.
- **Backpressure & throttling**: Honor `429 Retry-After` with jittered exponential backoff *per source tenant*, not globally, so one throttled customer doesn't stall everyone else.

---

## 3. Canonical Identifiers & Change Detection

### Identifiers Preserved End-to-End
Every stage from discovery to final UI citation carries the exact same lineage fields:

```json
{
  "source_system": "sharepoint",
  "source_id": "01ABQ7X9L2M...",
  "source_url": "https://acme.sharepoint.com/sites/fin/Expense-Policy.docx",
  "doc_id": "doc_8812",
  "version": "v7",
  "content_hash": "sha256:9f2a4c8e1d...",
  "tenant_id": "t_acme",
  "acl": ["grp:finance", "u_17"],
  "acl_hash": "sha256:31b0d7a4...",
  "classification": "CONFIDENTIAL"
}
```

| Field | How It Is Computed | Why It Matters |
| --- | --- | --- |
| `doc_id` | Deterministic hash / mapping of `(tenant_id, source_system, source_id)` | Survives file renames and folder moves within a source identity; prevents duplicate docs across connector retries |
| `version` | Source `etag` / `modified_time` or monotonic counter (`v7`, `v8`) | Distinguishes updates atomically for blue/green version swap |
| `content_hash` | `SHA-256(raw_bytes)` | Detects *no-op* metadata touches (e.g., someone renamed a file or re-saved unchanged bytes — **skip OCR & re-embedding!**) |
| `acl_hash` | `SHA-256(sorted(unique(acl)))` | Detects permission-only changes instantly without diffing huge arrays |

### Change Detection Decision Matrix (Per Sync Run)

| Condition | Action | Re-Parse? | Re-Embed? | Cost |
| --- | --- | --- | --- | --- |
| `doc_id` not in DB | **Ingest new** (`v1`) | Yes | Yes | High |
| `etag`/`mtime` changed **AND** `content_hash` changed | **Reprocess** (`vN+1`) | Yes | Yes | High |
| `etag`/`mtime` changed **BUT** `content_hash` identical and parser/embedding configuration is unchanged | Update metadata only | **No** | **No** | Near zero |
| `acl_hash` changed (content unchanged) | **ACL fast-path** across DB + both indices + cache | **No** | **No** | Very low |
| Gone from full listing OR delete event | **Delete fan-out** across all stores + cache | No | No | Low |

---

## 4. Document Lifecycle State Machine & Reliability

### Complete State Diagram

```mermaid
stateDiagram-v2
    [*] --> DISCOVERED: Sync / Webhook / Upload
    DISCOVERED --> INGESTING: Worker claims job
    INGESTING --> PROCESSING: Validated + raw bytes stored
    PROCESSING --> CHUNKING: Parsed / OCR + normalized
    CHUNKING --> EMBEDDING: Chunk records written
    EMBEDDING --> INDEXED: Vectors + BM25 upserted & verified

    INGESTING --> FAILED: Validation / malware reject / error
    PROCESSING --> FAILED: Corrupt file / parser crash
    CHUNKING --> FAILED: Unhandled structure error
    EMBEDDING --> FAILED: Provider 5xx / timeout

    FAILED --> RETRYING: Retryable & attempts < max
    RETRYING --> INGESTING: Resume from last failed stage
    FAILED --> DLQ: Non-retryable OR attempts >= max

    INDEXED --> SUPERSEDED: Newer version reaches INDEXED
    INDEXED --> DELETED: Source delete / retention purge
    SUPERSEDED --> DELETED: Old chunks purged
```

> **Note**: In the reference diagram, `DLQ` (Dead-Letter Queue) is the terminal holding queue after `N` retries for inspection, alerting, and manual replay. Store `failed_stage` and `last_error_code` so retries resume intelligently instead of re-running expensive OCR when only embedding hit a `503`.

### Retry Queue vs Dead-Letter Queue (Visualization)

```text
Main Queue:   [doc_901#v2] [doc_904#v1] [doc_907#v3] ... ──▶ Workers
                  │
                  │ transient error (429 / 503 / network timeout)
                  ▼
Retry Queue:  [attempt 1: +10s] [attempt 2: +60s] [attempt 3: +5m] (with jitter!)
                  │
                  │ attempts == max_retries (e.g. 5) OR poison pill (corrupt PDF)
                  ▼
DLQ:          [doc_842#v4 | stage=PROCESSING | err=EncryptedPDF] ──▶ Alert + Admin Replay UI
```

**Poison Pill Rule**: Classify errors explicitly into **retryable** (`429`, `502/503/504`, socket timeout, DB deadlock) vs **non-retryable** (password-protected PDF, malware hit, unsupported MIME, schema violation). Never retry a non-retryable error 5 times and waste worker capacity.

### Idempotency Guarantee
Every worker stage must be **safe to execute twice** (queues deliver *at-least-once*):
- **Deterministic chunk keys**: `chunk_id = f"{doc_id}#{version}#c{chunk_index:04d}"`
- **Database writes**: `INSERT ... ON CONFLICT (chunk_id) DO UPDATE ...`
- **Vector & Keyword writes**: `upsert(id=chunk_id, ...)` — never blind `insert` with random UUIDs!
- **Orchestration guard**: Do not order opaque ETags lexicographically. Compare a source-provided monotonic version/sequence when available; otherwise verify the job against the latest source state or a connector-issued generation before activation.

---

## 5. Zero-Gap Version Updates, Delete Fan-Out & ACL Propagation

### A. Atomic Version Swap (`v7 → v8`)
Never delete `v7` *before* indexing `v8` — during the 30–300 seconds it takes to parse/embed `v8`, users would get zero hits (an unsearchable blackout window)!

```text
t0: v7 is INDEXED and serving traffic.
t1: Source edit detected (v8). Register v8 (status=INGESTING).
t2: Parse, normalize, chunk, embed ONLY v8 chunks (doc_8812#v8#c0000..c0011).
t3: Upsert v8 chunks as inactive into the Metadata DB, Keyword Index, and Vector Index; verify all writes.
t4: In one Metadata DB transaction, set documents.active_version = "v8".
    The DB pointer is authoritative; retrieval re-checks it before context assembly.
t5: Mark v7 as SUPERSEDED → delete v7 chunk records from Vector + Keyword indices.
t6: Invalidate caches referencing doc_8812.
```

> **Subtle Edge Case (Mixed Versions in Top-K)**: Between upload and cleanup, multiple versions can exist in the indices. Use index `is_active` flags to reduce stale candidates, but treat the metadata DB's `active_version` as authoritative and re-check it before prompt assembly. Over-fetch if stale candidates could otherwise starve the result set.

### B. Delete Fan-Out (Every Store + Cache)
A deleted document left in *any* derived store is a compliance and hallucination bug ("ghost citations" pointing to 404 URLs).

```mermaid
flowchart LR
    DEL["Source Delete Detected<br/>(doc_8812 removed)"] --> FAN["Delete Fan-Out Coordinator<br/>(Durable Saga / Workflow)"]
    FAN --> M["Metadata DB<br/>doc.status = DELETED<br/>delete chunk rows"]
    FAN --> V["Vector Index<br/>delete where doc_id = doc_8812"]
    FAN --> K["Keyword Index<br/>delete where doc_id = doc_8812"]
    FAN --> CA["Redis Caches<br/>invalidate query / retrieval / answer caches"]
    FAN --> OB["Object / Doc Storage<br/>purge or hold per retention policy"]
```

### C. Permission Change Propagation (Fast Path)
Suppose `grp:finance` is revoked from `doc_8812`, or user `u_17` leaves `grp:finance`:
- **Document ACL change**: Apply the new ACL to the authoritative metadata first (denying newly revoked access), then patch **every chunk** in Vector + Keyword indices (no re-embedding), invalidate affected caches, and verify `acl_hash` convergence. Grant access only as each required index is ready.
- **User group membership change**: Update Identity/ACL cache immediately (e.g., via SCIM webhook or short TTL) — since queries compile the user's current `groups` list on every request, removing `u_17` from `grp:finance` revokes access on the **very next query** even if the document's ACL itself didn't change!
- **SLO**: Measure `permission_sync_lag = t_applied_in_all_indices - t_source_changed` as a first-class alertable SLO (e.g., `p95 < 5 min` webhook, `< 15 min` polled).

---

## 6. Reconciliation Loop & Freshness Metrics

Because distributed systems drop webhooks, fail fan-outs, and suffer partial writes, run a **periodic reconciliation job** (inspired by Kubernetes controllers):

```text
Reconciliation Loop (per tenant + connector):
  1. Fetch lightweight source manifest:  [(source_id, version/etag, acl_hash), ...]
  2. Fetch indexed manifest from DB:     [(source_id, active_version, acl_hash, chunk_count), ...]
  3. Sample or verify index counts:      Vector count(doc_id) == Keyword count(doc_id) == DB count(doc_id)
  4. Compute diff:
       • missing_in_db       ──▶ enqueue INGEST
       • version_mismatch    ──▶ enqueue REPROCESS
       • acl_hash_mismatch   ──▶ enqueue ACL_PATCH
       • orphan_in_db_or_idx ──▶ enqueue DELETE_FANOUT
       • chunk_count_drift   ──▶ enqueue REINDEX_DOC
  5. Emit drift metrics & alert if drift grows across 2 consecutive runs.
```

### Freshness SLIs (Per Source + Per Tenant)
- `source_last_synced_timestamp` — alerts if connector silently died or OAuth token expired
- `ingestion_lag_seconds` — `t_indexed - t_source_modified` (p50, p95, p99)
- `stage_latency_seconds` — broken down by `fetch`, `parse`, `ocr`, `chunk`, `embed`, `index`
- `dlq_depth` — count of unrecoverable failed documents
- `stale_document_count` — docs where source `etag` ≠ indexed `version` beyond SLA
- `permission_sync_lag_seconds` — time from ACL revocation to index+cache convergence

---

## 7. Staff Engineer Checklist (Common Pitfalls)

- **Don't skip `content_hash`**: SharePoint/Drive constantly bump `modified_time` for metadata edits; deduping on bytes saves 30–60% of embedding/OCR bills.
- **Don't use auto-increment/random IDs in vector DB**: You lose idempotency on queue retries.
- **Watch chunk-count drift after updates**: If `v7` had 14 chunks and `v8` has 9 chunks, a naive upsert leaves `c0009..c0013` orphaned from `v7`! Always namespace by `version` (`doc#v8#c0000`) and explicitly delete the old `version` prefix.
- **Track source OAuth token expiry proactively**: Silent connector failure is the #1 reason enterprise RAG apps feel "dumb" two weeks after launch.
