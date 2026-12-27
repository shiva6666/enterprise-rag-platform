import os
from typing import Any

import psycopg
import pytest

from rag_api import TenantScopedRepository
from rag_contracts import TenantContext


def _delete_test_tenants(admin_url: str, tenant_ids: tuple[str, ...]) -> None:
    # FORCE RLS applies even to non-superuser owner `rag_admin`, so scope each delete.
    with psycopg.connect(admin_url) as connection:
        for tenant_id in tenant_ids:
            with connection.transaction():
                connection.execute(
                    "SELECT set_config('app.current_tenant_id', %s, true)",
                    (tenant_id,),
                )
                connection.execute("DELETE FROM tenants WHERE tenant_id = %s", (tenant_id,))


def _seed_tenant_doc(
    admin_url: str,
    *,
    tenant_id: str,
    source_id: str,
    doc_id: str,
    external_source_id: str,
    title: str,
) -> None:
    with psycopg.connect(admin_url) as connection, connection.transaction():
        connection.execute(
            "SELECT set_config('app.current_tenant_id', %s, true)",
            (tenant_id,),
        )
        connection.execute(
            "INSERT INTO tenants (tenant_id, display_name) VALUES (%s, %s)",
            (tenant_id, f"Display {tenant_id}"),
        )
        connection.execute(
            """
            INSERT INTO sources (
                source_id, tenant_id, source_system, display_name, secret_ref
            ) VALUES (%s, %s, %s, %s, %s)
            """,
            (source_id, tenant_id, "upload", f"Source {tenant_id}", f"vault/{tenant_id}"),
        )
        connection.execute(
            """
            INSERT INTO documents (
                doc_id, tenant_id, source_id, external_source_id, title, acl_hash
            ) VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (doc_id, tenant_id, source_id, external_source_id, title, f"hash-{tenant_id}"),
        )


def test_cross_tenant_document_isolation_and_rls_hygiene() -> None:
    database_url = os.getenv("DATABASE_URL_APP")
    admin_url = os.getenv("DATABASE_URL_ADMIN")
    if database_url is None or admin_url is None:
        pytest.fail(
            "DATABASE_URL_APP and DATABASE_URL_ADMIN must be configured "
            "for the tenant isolation test"
        )

    tenant_ids = ("phase0-a", "phase0-b")
    _delete_test_tenants(admin_url, tenant_ids)
    _seed_tenant_doc(
        admin_url,
        tenant_id="phase0-a",
        source_id="phase0-source-a",
        doc_id="doc-phase0-a",
        external_source_id="a",
        title="A",
    )
    _seed_tenant_doc(
        admin_url,
        tenant_id="phase0-b",
        source_id="phase0-source-b",
        doc_id="doc-phase0-b",
        external_source_id="b",
        title="B",
    )

    try:
        with psycopg.connect(database_url) as connection:
            repository = TenantScopedRepository(connection)
            tenant_a = TenantContext(tenant_id="phase0-a", user_id="tester")
            tenant_b = TenantContext(tenant_id="phase0-b", user_id="tester")

            # 1. Cross-tenant get/list strictly isolated by RLS.
            assert repository.get(tenant_a, resource_id="doc-phase0-a") is not None
            assert repository.get(tenant_b, resource_id="doc-phase0-a") is None
            assert [d["doc_id"] for d in repository.list(tenant_a)] == ["doc-phase0-a"]
            assert [d["doc_id"] for d in repository.list(tenant_b)] == ["doc-phase0-b"]

            # 2. Missing TenantContext fails loudly.
            bad_ctx: Any = None
            with pytest.raises(TypeError, match="TenantContext"):
                repository.list(bad_ctx)

            # 3. Connection reuse hygiene: no tenant setting bleeds past transaction exit,
            #    and an unscoped query fails closed (0 rows).
            row = connection.execute(
                "SELECT current_setting('app.current_tenant_id', true)"
            ).fetchone()
            assert row is not None and row[0] in (None, "")
            assert connection.execute("SELECT doc_id FROM documents").fetchall() == []

            # 4. WITH CHECK rejects cross-tenant INSERT even on the app connection.
            with (
                pytest.raises(psycopg.errors.InsufficientPrivilege),
                repository._tenant_transaction(tenant_a),
            ):
                connection.execute(
                    """
                    INSERT INTO documents (
                        doc_id, tenant_id, source_id, external_source_id, title, acl_hash
                    ) VALUES ('doc-evil', 'phase0-b', 'phase0-source-b', 'evil', 'Evil', 'h')
                    """
                )

            # 5. The app role cannot mutate tenant records or delete audit rows.
            with (
                pytest.raises(psycopg.errors.InsufficientPrivilege),
                repository._tenant_transaction(tenant_a),
            ):
                connection.execute(
                    "UPDATE tenants SET display_name = 'changed' "
                    "WHERE tenant_id = 'phase0-a'"
                )

            with (
                pytest.raises(psycopg.errors.InsufficientPrivilege),
                repository._tenant_transaction(tenant_a),
            ):
                connection.execute("DELETE FROM audit_events")

        # 6. Chunk security fields are derived from the parent document and
        # existing chunks are updated when document ACL/classification changes.
        with psycopg.connect(admin_url) as connection, connection.transaction():
            connection.execute(
                "SELECT set_config('app.current_tenant_id', %s, true)",
                ("phase0-a",),
            )
            connection.execute(
                """
                INSERT INTO document_versions (
                    tenant_id, doc_id, version, content_hash, mime_type,
                    byte_size, raw_object_uri, status
                ) VALUES (
                    'phase0-a', 'doc-phase0-a', 'v1', 'content-hash',
                    'text/plain', 1, 's3://phase0-a/doc-phase0-a/v1/raw', 'INDEXED'
                )
                """
            )
            connection.execute(
                """
                INSERT INTO chunks (
                    chunk_id, tenant_id, doc_id, doc_version, chunk_index,
                    token_count, text, acl, classification_rank
                ) VALUES (
                    'doc-phase0-a#v1#c0000', 'phase0-a', 'doc-phase0-a',
                    'v1', 0, 1, 'text', ARRAY['grp:wrong'], 3
                )
                """
            )
            derived = connection.execute(
                "SELECT acl, classification_rank FROM chunks WHERE chunk_id = %s",
                ("doc-phase0-a#v1#c0000",),
            ).fetchone()
            assert derived == ([], 1)

            connection.execute(
                """
                UPDATE documents
                   SET acl = ARRAY['grp:eng'], classification = 'RESTRICTED'
                 WHERE tenant_id = 'phase0-a' AND doc_id = 'doc-phase0-a'
                """
            )
            propagated = connection.execute(
                "SELECT acl, classification_rank FROM chunks WHERE chunk_id = %s",
                ("doc-phase0-a#v1#c0000",),
            ).fetchone()
            assert propagated == (["grp:eng"], 3)

            connection.execute(
                """
                UPDATE documents
                   SET acl = '{}', classification = 'INTERNAL'
                 WHERE tenant_id = 'phase0-a' AND doc_id = 'doc-phase0-a'
                """
            )
    finally:
        _delete_test_tenants(admin_url, tenant_ids)
