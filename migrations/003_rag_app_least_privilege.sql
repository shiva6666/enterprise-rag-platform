BEGIN;

-- Existing installations may have inherited broad table privileges from the
-- Postgres initialization defaults. Explicitly remove mutation privileges
-- that tenants and audit rows must never receive.
REVOKE INSERT, UPDATE, DELETE ON TABLE tenants FROM rag_app;
REVOKE UPDATE, DELETE ON TABLE audit_events FROM rag_app;

GRANT SELECT ON TABLE tenants TO rag_app;
GRANT SELECT, INSERT ON TABLE audit_events TO rag_app;

INSERT INTO schema_migrations (version) VALUES ('003_rag_app_least_privilege')
ON CONFLICT (version) DO NOTHING;

COMMIT;
