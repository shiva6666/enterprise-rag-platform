BEGIN;

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS tenants (
    tenant_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    isolation_tier TEXT NOT NULL DEFAULT 'shared'
        CHECK (isolation_tier IN ('shared', 'namespace', 'dedicated')),
    data_region TEXT NOT NULL DEFAULT 'us-east-1',
    allow_external_llm BOOLEAN NOT NULL DEFAULT false,
    kms_key_arn TEXT,
    config_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS sources (
    source_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    source_system TEXT NOT NULL,
    display_name TEXT NOT NULL,
    secret_ref TEXT NOT NULL,
    sync_cursor TEXT,
    last_synced_at TIMESTAMPTZ,
    health_status TEXT NOT NULL DEFAULT 'healthy',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, source_id)
);

CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    source_id TEXT NOT NULL,
    external_source_id TEXT NOT NULL,
    source_url TEXT,
    title TEXT NOT NULL,
    author TEXT,
    department TEXT,
    active_version TEXT,
    status TEXT NOT NULL DEFAULT 'DISCOVERED'
        CHECK (status IN (
            'DISCOVERED', 'INGESTING', 'PROCESSING', 'CHUNKING',
            'EMBEDDING', 'INDEXED', 'FAILED', 'RETRYING', 'DELETED', 'SUPERSEDED'
        )),
    classification TEXT NOT NULL DEFAULT 'INTERNAL'
        CHECK (classification IN ('PUBLIC', 'INTERNAL', 'CONFIDENTIAL', 'RESTRICTED')),
    classification_rank SMALLINT NOT NULL DEFAULT 1,
    acl TEXT[] NOT NULL DEFAULT '{}',
    acl_hash TEXT NOT NULL,
    pii_detected BOOLEAN NOT NULL DEFAULT false,
    injection_flagged BOOLEAN NOT NULL DEFAULT false,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, doc_id),
    UNIQUE (tenant_id, source_id, external_source_id),
    FOREIGN KEY (tenant_id, source_id) REFERENCES sources(tenant_id, source_id) ON DELETE CASCADE
);

CREATE OR REPLACE FUNCTION set_document_classification_rank()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.classification_rank := CASE NEW.classification
        WHEN 'PUBLIC' THEN 0 WHEN 'INTERNAL' THEN 1
        WHEN 'CONFIDENTIAL' THEN 2 WHEN 'RESTRICTED' THEN 3
    END;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS documents_classification_rank ON documents;
CREATE TRIGGER documents_classification_rank
BEFORE INSERT OR UPDATE ON documents
FOR EACH ROW EXECUTE FUNCTION set_document_classification_rank();

CREATE TABLE IF NOT EXISTS document_versions (
    doc_id TEXT NOT NULL,
    version TEXT NOT NULL,
    tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    content_hash TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    byte_size BIGINT NOT NULL,
    raw_object_uri TEXT NOT NULL,
    parsed_object_uri TEXT,
    status TEXT NOT NULL,
    failed_stage TEXT,
    last_error_code TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    source_modified_at TIMESTAMPTZ,
    indexed_at TIMESTAMPTZ,
    PRIMARY KEY (tenant_id, doc_id, version),
    FOREIGN KEY (tenant_id, doc_id) REFERENCES documents(tenant_id, doc_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS ingestion_jobs (
    job_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    doc_id TEXT NOT NULL,
    version TEXT NOT NULL,
    stage TEXT NOT NULL,
    status TEXT NOT NULL
        CHECK (status IN ('QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'RETRYING', 'DLQ')),
    idempotency_key TEXT NOT NULL,
    attempt_count SMALLINT NOT NULL DEFAULT 0,
    failed_stage TEXT,
    last_error_code TEXT,
    available_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, idempotency_key),
    FOREIGN KEY (tenant_id, doc_id, version)
        REFERENCES document_versions(tenant_id, doc_id, version) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS chunks (
    chunk_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    doc_id TEXT NOT NULL,
    doc_version TEXT NOT NULL,
    parent_chunk_id TEXT,
    chunk_index INTEGER NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT false,
    section_heading TEXT,
    page_number INTEGER,
    char_start INTEGER,
    char_end INTEGER,
    token_count INTEGER NOT NULL,
    text TEXT NOT NULL,
    acl TEXT[] NOT NULL,
    classification_rank SMALLINT NOT NULL,
    embedding_model TEXT,
    embedding_version TEXT,
    embedding_dim INTEGER,
    embedding vector(1024),
    tsv tsvector GENERATED ALWAYS AS (
        setweight(to_tsvector('english', coalesce(section_heading, '')), 'A') ||
        setweight(to_tsvector('english', coalesce(text, '')), 'B')
    ) STORED,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, chunk_id),
    FOREIGN KEY (tenant_id, doc_id) REFERENCES documents(tenant_id, doc_id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, doc_id, doc_version)
        REFERENCES document_versions(tenant_id, doc_id, version) ON DELETE CASCADE
);

CREATE OR REPLACE FUNCTION sync_chunk_security_fields()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    parent_acl TEXT[];
    parent_classification_rank SMALLINT;
BEGIN
    SELECT d.acl, d.classification_rank
      INTO parent_acl, parent_classification_rank
      FROM documents AS d
     WHERE d.tenant_id = NEW.tenant_id
       AND d.doc_id = NEW.doc_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'document % does not exist for tenant %', NEW.doc_id, NEW.tenant_id;
    END IF;

    NEW.acl := parent_acl;
    NEW.classification_rank := parent_classification_rank;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS chunks_security_fields ON chunks;
CREATE TRIGGER chunks_security_fields
BEFORE INSERT OR UPDATE ON chunks
FOR EACH ROW EXECUTE FUNCTION sync_chunk_security_fields();

CREATE OR REPLACE FUNCTION propagate_document_security_fields()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.acl IS DISTINCT FROM OLD.acl
       OR NEW.classification_rank IS DISTINCT FROM OLD.classification_rank THEN
        UPDATE chunks
           SET acl = NEW.acl,
               classification_rank = NEW.classification_rank
         WHERE tenant_id = NEW.tenant_id
           AND doc_id = NEW.doc_id;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS documents_security_fields ON documents;
CREATE TRIGGER documents_security_fields
AFTER UPDATE OF acl, classification, classification_rank ON documents
FOR EACH ROW EXECUTE FUNCTION propagate_document_security_fields();

CREATE TABLE IF NOT EXISTS audit_events (
    event_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    trace_id TEXT,
    actor_user_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    resource_ids TEXT[] NOT NULL DEFAULT '{}',
    decision TEXT NOT NULL
        CHECK (decision IN ('ALLOW', 'DENY', 'REDACT')),
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_chunks_tenant_active ON chunks (tenant_id, is_active);
CREATE INDEX IF NOT EXISTS idx_chunks_doc_ver ON chunks (doc_id, doc_version);
CREATE INDEX IF NOT EXISTS idx_chunks_acl_gin ON chunks USING GIN (acl);
CREATE INDEX IF NOT EXISTS idx_chunks_tsv_gin ON chunks USING GIN (tsv);
CREATE INDEX IF NOT EXISTS idx_chunks_embedding_hnsw
    ON chunks USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 128);

ALTER TABLE sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE document_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE ingestion_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_events ENABLE ROW LEVEL SECURITY;

ALTER TABLE sources FORCE ROW LEVEL SECURITY;
ALTER TABLE tenants FORCE ROW LEVEL SECURITY;
ALTER TABLE documents FORCE ROW LEVEL SECURITY;
ALTER TABLE document_versions FORCE ROW LEVEL SECURITY;
ALTER TABLE chunks FORCE ROW LEVEL SECURITY;
ALTER TABLE ingestion_jobs FORCE ROW LEVEL SECURITY;
ALTER TABLE audit_events FORCE ROW LEVEL SECURITY;

DO $$
DECLARE
    table_name text;
    policy_name text;
BEGIN
    FOREACH table_name IN ARRAY ARRAY[
        'tenants', 'sources', 'documents', 'document_versions',
        'chunks', 'ingestion_jobs', 'audit_events'
    ]
    LOOP
        policy_name := 'tenant_isolation_' || table_name;
        EXECUTE format(
            'DROP POLICY IF EXISTS %I ON %I',
            policy_name,
            table_name
        );
        EXECUTE format(
            'CREATE POLICY %I ON %I
             USING (tenant_id = current_setting(''app.current_tenant_id'', true))
             WITH CHECK (tenant_id = current_setting(''app.current_tenant_id'', true))',
            policy_name,
            table_name
        );
    END LOOP;
END;
$$;

GRANT USAGE ON SCHEMA public TO rag_app;
GRANT SELECT ON tenants TO rag_app;
REVOKE INSERT, UPDATE, DELETE ON tenants FROM rag_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON sources, documents, document_versions, chunks, ingestion_jobs TO rag_app;
GRANT SELECT, INSERT ON audit_events TO rag_app;
REVOKE UPDATE, DELETE ON audit_events FROM rag_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO rag_app;

INSERT INTO schema_migrations (version) VALUES ('001_phase0_core')
ON CONFLICT (version) DO NOTHING;

COMMIT;
