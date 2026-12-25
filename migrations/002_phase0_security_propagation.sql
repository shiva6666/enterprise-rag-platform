BEGIN;

-- Keep the derived chunk security fields authoritative for both fresh and
-- already-initialized Phase 0 databases.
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

INSERT INTO schema_migrations (version) VALUES ('002_phase0_security_propagation')
ON CONFLICT (version) DO NOTHING;

COMMIT;
