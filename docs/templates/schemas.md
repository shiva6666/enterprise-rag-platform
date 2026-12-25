# Canonical Schemas & Interface Contracts

> Copy-pasteable Day-1 reference schemas aligned across all 3 reference diagrams. Designed for PostgreSQL 16+ (with `pgvector`), OpenSearch, Qdrant, and a TypeScript/Python API boundary.

---

## 1. PostgreSQL Core Metadata + RLS Schema (System of Record)

```sql
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ─── Tenants & Governance ──────────────────────────────────────────────
CREATE TABLE tenants (
    tenant_id           TEXT PRIMARY KEY,              -- e.g. 't_acme'
    display_name        TEXT NOT NULL,
    isolation_tier      TEXT NOT NULL DEFAULT 'shared' -- 'shared' | 'namespace' | 'dedicated'
                        CHECK (isolation_tier IN ('shared', 'namespace', 'dedicated')),
    data_region         TEXT NOT NULL DEFAULT 'us-east-1',
    allow_external_llm  BOOLEAN NOT NULL DEFAULT false,
    kms_key_arn         TEXT,
    config_json         JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ─── Data Sources & Sync Cursors ───────────────────────────────────────
CREATE TABLE sources (
    source_id           TEXT NOT NULL,                 -- internal connector instance ID
    tenant_id           TEXT NOT NULL REFERENCES tenants(tenant_id),
    source_system       TEXT NOT NULL,                 -- 'sharepoint' | 'gdrive' | 'confluence' | 'upload'
    display_name        TEXT NOT NULL,
    secret_ref          TEXT NOT NULL,                 -- vault/KMS ARN — NEVER raw secrets!
    sync_cursor         TEXT,                          -- opaque deltaToken / watermark
    last_synced_at      TIMESTAMPTZ,
    health_status       TEXT NOT NULL DEFAULT 'healthy',
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, source_id)
);
ALTER TABLE sources ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation_sources ON sources
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

-- ─── Documents (Logical Entity) ────────────────────────────────────────
CREATE TABLE documents (
    doc_id              TEXT NOT NULL,                 -- deterministic: 'doc_' || left(sha256(tenant|source|external_id), 16)
    tenant_id           TEXT NOT NULL REFERENCES tenants(tenant_id),
    source_id           TEXT NOT NULL,
    external_source_id  TEXT NOT NULL,                 -- source system's own immutable ID
    source_url          TEXT,
    title               TEXT NOT NULL,
    author              TEXT,
    department          TEXT,
    active_version      TEXT,                          -- flipped atomically once new version is INDEXED
    status              TEXT NOT NULL DEFAULT 'DISCOVERED'
                        CHECK (status IN (
                            'DISCOVERED','INGESTING','PROCESSING','CHUNKING',
                            'EMBEDDING','INDEXED','FAILED','RETRYING','DELETED','SUPERSEDED'
                        )),
    classification      TEXT NOT NULL DEFAULT 'INTERNAL'
                        CHECK (classification IN ('PUBLIC','INTERNAL','CONFIDENTIAL','RESTRICTED')),
    classification_rank SMALLINT NOT NULL DEFAULT 1,   -- 0=PUBLIC, 1=INTERNAL, 2=CONFIDENTIAL, 3=RESTRICTED
    acl                 TEXT[] NOT NULL DEFAULT '{}',  -- e.g. {'grp:finance','u_17'}
    acl_hash            TEXT NOT NULL,                 -- sha256(sorted(unique(acl)))
    pii_detected        BOOLEAN NOT NULL DEFAULT false,
    injection_flagged   BOOLEAN NOT NULL DEFAULT false,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, doc_id),
    UNIQUE (tenant_id, source_id, external_source_id),
    FOREIGN KEY (tenant_id, source_id) REFERENCES sources(tenant_id, source_id)
);

-- ─── Document Versions (Immutable Lineage) ─────────────────────────────
CREATE TABLE document_versions (
    doc_id              TEXT NOT NULL,
    version             TEXT NOT NULL,                 -- e.g. 'v7' or source etag hash
    tenant_id           TEXT NOT NULL REFERENCES tenants(tenant_id),
    content_hash        TEXT NOT NULL,                 -- sha256(raw_bytes)
    mime_type           TEXT NOT NULL,
    byte_size           BIGINT NOT NULL,
    raw_object_uri      TEXT NOT NULL,                 -- s3://bucket/tenant/doc_id/v7/original.docx
    parsed_object_uri   TEXT,                          -- s3://bucket/tenant/doc_id/v7/parsed.json
    status              TEXT NOT NULL,
    failed_stage        TEXT,
    last_error_code     TEXT,
    retry_count         INT NOT NULL DEFAULT 0,
    chunk_count         INT NOT NULL DEFAULT 0,
    source_modified_at  TIMESTAMPTZ,
    indexed_at          TIMESTAMPTZ,
    PRIMARY KEY (tenant_id, doc_id, version),
    FOREIGN KEY (tenant_id, doc_id) REFERENCES documents(tenant_id, doc_id) ON DELETE CASCADE
);
ALTER TABLE document_versions ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation_document_versions ON document_versions
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

-- ─── Durable Ingestion Jobs ────────────────────────────────────────────
CREATE TABLE ingestion_jobs (
    job_id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           TEXT NOT NULL REFERENCES tenants(tenant_id),
    doc_id              TEXT NOT NULL,
    version             TEXT NOT NULL,
    stage               TEXT NOT NULL,
    status              TEXT NOT NULL
                        CHECK (status IN ('QUEUED','RUNNING','SUCCEEDED','FAILED','RETRYING','DLQ')),
    idempotency_key     TEXT NOT NULL,
    attempt_count       SMALLINT NOT NULL DEFAULT 0,
    failed_stage        TEXT,
    last_error_code     TEXT,
    available_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, idempotency_key),
    FOREIGN KEY (tenant_id, doc_id, version)
        REFERENCES document_versions(tenant_id, doc_id, version) ON DELETE CASCADE
);
ALTER TABLE ingestion_jobs ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation_ingestion_jobs ON ingestion_jobs
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

-- ─── Chunks (Deterministic IDs, Derived Vectors Optional Here) ─────────
CREATE TABLE chunks (
    chunk_id            TEXT NOT NULL,                 -- 'doc_8812#v7#c0002'
    tenant_id           TEXT NOT NULL REFERENCES tenants(tenant_id),
    doc_id              TEXT NOT NULL,
    doc_version         TEXT NOT NULL,
    parent_chunk_id     TEXT,                          -- optional for Parent-Child retrieval
    chunk_index         INT NOT NULL,
    is_active           BOOLEAN NOT NULL DEFAULT false,
    section_heading     TEXT,
    page_number         INT,
    char_start          INT,
    char_end            INT,
    token_count         INT NOT NULL,
    text                TEXT NOT NULL,
    -- Denormalized security fields for fast pre-filtered search
    acl                 TEXT[] NOT NULL,
    classification_rank SMALLINT NOT NULL,
    -- Optional MVP inline search columns (remove when peeled to Qdrant/OpenSearch)
    embedding_model     TEXT,
    embedding_version   TEXT,
    embedding_dim       INT,
    embedding           vector(1024),
    tsv                 tsvector GENERATED ALWAYS AS (
                            setweight(to_tsvector('english', coalesce(section_heading, '')), 'A') ||
                            setweight(to_tsvector('english', coalesce(text, '')), 'B')
                        ) STORED,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, chunk_id),
    FOREIGN KEY (tenant_id, doc_id) REFERENCES documents(tenant_id, doc_id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, doc_id, doc_version)
        REFERENCES document_versions(tenant_id, doc_id, version) ON DELETE CASCADE
);

CREATE INDEX idx_chunks_tenant_active ON chunks (tenant_id, is_active);
CREATE INDEX idx_chunks_doc_ver       ON chunks (doc_id, doc_version);
CREATE INDEX idx_chunks_acl_gin       ON chunks USING GIN (acl);
CREATE INDEX idx_chunks_tsv_gin       ON chunks USING GIN (tsv);
-- HNSW index for MVP (pgvector)
CREATE INDEX idx_chunks_embedding_hnsw
    ON chunks USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 128);

-- ─── Immutable Security Audit Events ───────────────────────────────────
CREATE TABLE audit_events (
    event_id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    trace_id            TEXT,
    actor_user_id       TEXT NOT NULL,
    event_type          TEXT NOT NULL,                 -- 'QUERY','DOC_READ','ACCESS_DENIED','TOOL_DENIED','EGRESS_BLOCK'
    resource_ids        TEXT[] NOT NULL DEFAULT '{}',  -- doc_ids / chunk_ids ONLY (no restricted text!)
    decision            TEXT NOT NULL,                 -- 'ALLOW' | 'DENY' | 'REDACT'
    metadata            JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ─── Row-Level Security (Hard Tenant Backstop) ─────────────────────────
ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE chunks    ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_events ENABLE ROW LEVEL SECURITY;

CREATE POLICY tenant_isolation_documents ON documents
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

CREATE POLICY tenant_isolation_chunks ON chunks
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

CREATE POLICY tenant_isolation_audit_events ON audit_events
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

-- Force RLS even for table owners in application databases.
ALTER TABLE sources FORCE ROW LEVEL SECURITY;
ALTER TABLE tenants FORCE ROW LEVEL SECURITY;
ALTER TABLE documents FORCE ROW LEVEL SECURITY;
ALTER TABLE document_versions FORCE ROW LEVEL SECURITY;
ALTER TABLE chunks FORCE ROW LEVEL SECURITY;
ALTER TABLE ingestion_jobs FORCE ROW LEVEL SECURITY;
ALTER TABLE audit_events FORCE ROW LEVEL SECURITY;
```

---

## 2. Qdrant Collection Payload Schema (When Peeling Out Vectors)

```json
{
  "collection_name": "chunks_emb_v3_live",
  "vectors": {
    "size": 1024,
    "distance": "Cosine"
  },
  "payload_indexes": {
    "tenant_id": { "type": "keyword", "is_tenant": true },
    "acl": { "type": "keyword" },
    "classification_rank": { "type": "integer" },
    "is_active": { "type": "bool" },
    "doc_id": { "type": "keyword" },
    "source_system": { "type": "keyword" },
    "department": { "type": "keyword" }
  },
  "example_point": {
    "id": "uuid5_of(doc_8812#v7#c0002)",
    "vector": [0.021, -0.115, 0.083],
    "payload": {
      "chunk_id": "doc_8812#v7#c0002",
      "doc_id": "doc_8812",
      "doc_version": "v7",
      "tenant_id": "t_acme",
      "acl": ["grp:finance", "grp:emea-staff"],
      "classification_rank": 2,
      "is_active": true,
      "source_system": "sharepoint",
      "embedding_model": "emb-v3",
      "embedding_dim": 1024
    }
  }
}
```
*(Qdrant requires UUID/int64 point IDs; use deterministic `uuid5(NAMESPACE_URL, chunk_id)` so upserts remain 100% idempotent!)*

---

## 3. OpenSearch Keyword Index Mapping (BM25 + Dual Analyzers)

```json
{
  "mappings": {
    "dynamic": "strict",
    "properties": {
      "chunk_id":            { "type": "keyword" },
      "doc_id":              { "type": "keyword" },
      "doc_version":         { "type": "keyword" },
      "tenant_id":           { "type": "keyword" },
      "acl":                 { "type": "keyword" },
      "classification_rank": { "type": "integer" },
      "is_active":           { "type": "boolean" },
      "source_system":       { "type": "keyword" },
      "title": {
        "type": "text",
        "analyzer": "english",
        "fields": { "exact": { "type": "keyword" } }
      },
      "section_heading": {
        "type": "text",
        "analyzer": "english"
      },
      "text": {
        "type": "text",
        "analyzer": "english",
        "fields": {
          "raw": { "type": "text", "analyzer": "standard" }
        }
      },
      "codes": {
        "type": "keyword"
      }
    }
  }
}
```
*Query with `multi_match` boosting `title^3`, `section_heading^2`, `text.raw^1.5`, `text^1`, `codes^4` so exact IDs like `EXP-2026-409` always win.*

---

## 4. TypeScript / API Contracts (`packages/contracts`)

```ts
export type Classification = 'PUBLIC' | 'INTERNAL' | 'CONFIDENTIAL' | 'RESTRICTED';

export interface TenantContext {
  tenantId: string;
  userId: string;
  groups: string[];              // flattened transitive closure from SCIM
  roles: string[];
  maxClassification: Classification;
  maxClassificationRank: 0 | 1 | 2 | 3;
  traceId: string;
}

export interface ChatRequest {
  conversationId?: string;
  query: string;
  filters?: {
    sourceSystems?: string[];
    department?: string;
    modifiedAfter?: string;      // ISO-8601
  };
}

export interface CitationRecord {
  marker: string;                // "S1"
  chunkId: string;               // "doc_8812#v6#c0002"
  docId: string;                 // "doc_8812"
  sourceVersion: string;         // "v6"
  title: string;
  sectionHeading?: string;
  pageNumber?: number;
  updatedAt?: string;
  sourceUrl?: string;
  excerpt: string;               // bounded preview snippet
}

// SSE Event Envelope streamed from POST /v1/chat/stream
export type ChatStreamEvent =
  | { event: 'meta';      data: { traceId: string; standaloneQuery: string; fallback?: string } }
  | { event: 'token';     data: { delta: string } }
  | { event: 'citations'; data: { citations: CitationRecord[]; strippedInvalidMarkers: string[] } }
  | { event: 'done';      data: { finishReason: 'stop' | 'abstention' | 'denied' | 'error'; latencyMs: number } };
```
