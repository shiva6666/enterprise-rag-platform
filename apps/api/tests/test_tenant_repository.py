import os

import psycopg
import pytest

from rag_api import TenantScopedRepository
from rag_contracts import TenantContext


def test_cross_tenant_document_read_is_rejected_by_rls() -> None:
    database_url = os.getenv("DATABASE_URL_APP")
    admin_url = os.getenv("DATABASE_URL_ADMIN")
    if database_url is None or admin_url is None:
        pytest.fail(
            "DATABASE_URL_APP and DATABASE_URL_ADMIN must be configured for the tenant isolation test"
        )

    with psycopg.connect(admin_url) as connection:
        connection.execute("DELETE FROM tenants WHERE tenant_id IN ('phase0-a', 'phase0-b')")
        connection.execute(
            "INSERT INTO tenants (tenant_id, display_name) VALUES (%s, %s), (%s, %s)",
            ("phase0-a", "Phase 0 A", "phase0-b", "Phase 0 B"),
        )
        connection.execute(
            """
            INSERT INTO sources (
                source_id, tenant_id, source_system, display_name, secret_ref
            ) VALUES (%s, %s, %s, %s, %s), (%s, %s, %s, %s, %s)
            """,
            (
                "phase0-source-a", "phase0-a", "upload", "Phase 0 A", "vault/test-a",
                "phase0-source-b", "phase0-b", "upload", "Phase 0 B", "vault/test-b",
            ),
        )
        connection.execute(
            """
            INSERT INTO documents (
                doc_id, tenant_id, source_id, external_source_id, title, acl_hash
            ) VALUES (%s, %s, %s, %s, %s, %s), (%s, %s, %s, %s, %s, %s)
            """,
            (
                "doc-phase0-a", "phase0-a", "phase0-source-a", "a", "A", "hash-a",
                "doc-phase0-b", "phase0-b", "phase0-source-b", "b", "B", "hash-b",
            ),
        )
        connection.commit()

    try:
        with psycopg.connect(database_url) as connection:
            repository = TenantScopedRepository(connection)
            tenant_a = TenantContext(tenant_id="phase0-a", user_id="tester")
            tenant_b = TenantContext(tenant_id="phase0-b", user_id="tester")
            assert repository.get(tenant_a, resource_id="doc-phase0-a") is not None
            assert repository.get(tenant_b, resource_id="doc-phase0-a") is None
    finally:
        with psycopg.connect(admin_url) as connection:
            connection.execute("DELETE FROM tenants WHERE tenant_id IN ('phase0-a', 'phase0-b')")
            connection.commit()
