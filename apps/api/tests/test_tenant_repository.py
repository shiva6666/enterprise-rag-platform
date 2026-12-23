import os

import psycopg
import pytest

from rag_api import TenantScopedRepository
from rag_contracts import TenantContext


def test_cross_tenant_document_read_is_rejected_by_rls() -> None:
    database_url = os.getenv("DATABASE_URL_APP")
    if database_url is None:
        pytest.skip("DATABASE_URL_APP is not configured")

    with psycopg.connect(database_url) as connection:
        tenant_a = TenantContext(tenant_id="phase0-a", user_id="tester")
        tenant_b = TenantContext(tenant_id="phase0-b", user_id="tester")

        with connection.transaction():
            connection.execute(
                "SELECT set_config('app.current_tenant_id', %s, true)",
                (tenant_a.tenant_id,),
            )
            connection.execute(
                """
                INSERT INTO tenants (
                    tenant_id, display_name
                ) VALUES (%s, %s)
                ON CONFLICT (tenant_id) DO NOTHING
                """,
                ("phase0-a", "Phase 0 A"),
            )
            connection.execute(
                """
                INSERT INTO tenants (
                    tenant_id, display_name
                ) VALUES (%s, %s)
                ON CONFLICT (tenant_id) DO NOTHING
                """,
                ("phase0-b", "Phase 0 B"),
            )
            connection.execute(
                """
                INSERT INTO sources (
                    source_id, tenant_id, source_system, display_name, secret_ref
                ) VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (source_id) DO UPDATE SET display_name = EXCLUDED.display_name
                """,
                ("phase0-source-a", "phase0-a", "upload", "Phase 0 A", "vault/test-a"),
            )
            connection.execute(
                "SELECT set_config('app.current_tenant_id', %s, true)",
                (tenant_b.tenant_id,),
            )
            connection.execute(
                """
                INSERT INTO sources (
                    source_id, tenant_id, source_system, display_name, secret_ref
                ) VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (source_id) DO UPDATE SET display_name = EXCLUDED.display_name
                """,
                ("phase0-source-b", "phase0-b", "upload", "Phase 0 B", "vault/test-b"),
            )
            connection.execute(
                "SELECT set_config('app.current_tenant_id', %s, true)",
                (tenant_a.tenant_id,),
            )
            connection.execute(
                """
                INSERT INTO documents (
                    doc_id, tenant_id, source_id, external_source_id, title, acl_hash
                ) VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (doc_id) DO UPDATE SET title = EXCLUDED.title
                """,
                ("doc-phase0-a", "phase0-a", "phase0-source-a", "a", "A", "hash-a"),
            )
            connection.execute(
                "SELECT set_config('app.current_tenant_id', %s, true)",
                (tenant_b.tenant_id,),
            )
            connection.execute(
                """
                INSERT INTO documents (
                    doc_id, tenant_id, source_id, external_source_id, title, acl_hash
                ) VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (doc_id) DO UPDATE SET title = EXCLUDED.title
                """,
                ("doc-phase0-b", "phase0-b", "phase0-source-b", "b", "B", "hash-b"),
            )

        repository = TenantScopedRepository(connection)
        assert repository.get(tenant_a, resource_id="doc-phase0-a") is not None
        assert repository.get(tenant_b, resource_id="doc-phase0-a") is None

        with connection.transaction():
            connection.execute("DELETE FROM tenants WHERE tenant_id IN ('phase0-a', 'phase0-b')")

