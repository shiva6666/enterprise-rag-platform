"""Queue-consumer worker draining `ingestion_jobs` for a tenant (Phase 1)."""

from __future__ import annotations

import json
import os
import time
from typing import Any

import psycopg

from rag_contracts import (
    Classification,
    DeterministicHashEmbeddingProvider,
    EmbeddingProvider,
    TenantContext,
)
from rag_ingest.embeddings import OpenAICompatibleEmbeddingProvider
from rag_ingest.pipeline import IngestResult, ingest_document
from rag_ingest.storage import ObjectStore, S3ObjectStore


def process_next_job(
    connection: psycopg.Connection[Any],
    object_store: ObjectStore,
    embedder: EmbeddingProvider,
    *,
    tenant_id: str,
) -> IngestResult | None:
    """Claim and process a single QUEUED/RETRYING job for `tenant_id` using SKIP LOCKED."""
    with connection.transaction():
        connection.execute(
            "SELECT set_config('app.current_tenant_id', %s, true)",
            (tenant_id,),
        )
        row = connection.execute(
            """
            SELECT j.job_id, j.doc_id, j.version, j.attempt_count,
                   d.source_id, d.external_source_id, d.title, d.source_url,
                   d.acl, d.classification,
                   v.raw_object_uri, v.mime_type
            FROM ingestion_jobs AS j
            JOIN documents AS d
              ON d.tenant_id = j.tenant_id AND d.doc_id = j.doc_id
            JOIN document_versions AS v
              ON v.tenant_id = j.tenant_id AND v.doc_id = j.doc_id AND v.version = j.version
            WHERE j.status IN ('QUEUED', 'RETRYING')
              AND j.available_at <= now()
            ORDER BY j.created_at
            FOR UPDATE OF j SKIP LOCKED
            LIMIT 1
            """
        ).fetchone()
        if row is None:
            return None

        (
            job_id,
            doc_id,
            version,
            attempt_count,
            source_id,
            external_source_id,
            title,
            source_url,
            acl,
            classification,
            raw_uri,
            mime_type,
        ) = row

        connection.execute(
            """
            UPDATE ingestion_jobs
               SET status = 'RUNNING', attempt_count = attempt_count + 1, updated_at = now()
             WHERE job_id = %s
            """,
            (job_id,),
        )

    del mime_type
    filename = raw_uri.rsplit("/", 1)[-1]
    ctx = TenantContext(
        tenant_id=tenant_id,
        user_id="svc:ingest-worker",
        max_classification=Classification(classification),
        trace_id=f"job-{job_id}",
    )

    try:
        raw_bytes = object_store.get_bytes(raw_uri)
        result = ingest_document(
            connection,
            object_store,
            embedder,
            ctx,
            source_id=source_id,
            external_source_id=external_source_id,
            filename=filename,
            raw_bytes=raw_bytes,
            title=title,
            version=version,
            acl=tuple(acl or ()),
            classification=Classification(classification),
            source_url=source_url,
        )
    except Exception as exc:
        next_status = "DLQ" if attempt_count + 1 >= 3 else "RETRYING"
        with connection.transaction():
            connection.execute(
                "SELECT set_config('app.current_tenant_id', %s, true)",
                (tenant_id,),
            )
            connection.execute(
                """
                UPDATE ingestion_jobs
                   SET status = %s,
                       failed_stage = 'PIPELINE',
                       last_error_code = %s,
                       available_at = now() + interval '10 seconds',
                       updated_at = now()
                 WHERE job_id = %s
                """,
                (next_status, type(exc).__name__, job_id),
            )
            connection.execute(
                """
                UPDATE document_versions
                   SET status = 'FAILED', failed_stage = 'PIPELINE', last_error_code = %s
                 WHERE tenant_id = %s AND doc_id = %s AND version = %s
                """,
                (type(exc).__name__, tenant_id, doc_id, version),
            )
        raise

    with connection.transaction():
        connection.execute(
            "SELECT set_config('app.current_tenant_id', %s, true)",
            (tenant_id,),
        )
        connection.execute(
            """
            UPDATE ingestion_jobs
               SET status = 'SUCCEEDED', stage = 'INDEXED', updated_at = now()
             WHERE job_id = %s
            """,
            (job_id,),
        )
    return result


def build_embedder_from_env() -> EmbeddingProvider:
    base_url = os.environ.get("EMBEDDING_BASE_URL", "").strip()
    if base_url:
        return OpenAICompatibleEmbeddingProvider(
            base_url=base_url,
            api_key=os.environ.get("EMBEDDING_API_KEY", ""),
            model_name=os.environ.get("EMBEDDING_MODEL", "text-embedding-3-large"),
            model_version=os.environ.get("EMBEDDING_MODEL_VERSION", "v1"),
        )
    return DeterministicHashEmbeddingProvider()


def build_object_store_from_env() -> S3ObjectStore:
    store = S3ObjectStore(
        endpoint_url=os.environ.get("S3_ENDPOINT_URL", "http://127.0.0.1:8333"),
        bucket=os.environ.get("S3_BUCKET", "rag-documents"),
        access_key_id=os.environ.get("S3_ACCESS_KEY_ID", "localdev_access_key"),
        secret_access_key=os.environ.get(
            "S3_SECRET_ACCESS_KEY", "localdev_secret_key_change_me"
        ),
        region=os.environ.get("S3_REGION", "us-east-1"),
    )
    store.ensure_bucket()
    return store


def main() -> None:
    dsn = os.environ["DATABASE_URL_APP"]
    tenant_ids = [t.strip() for t in os.environ.get("WORKER_TENANT_IDS", "t_dev").split(",") if t]
    store = build_object_store_from_env()
    embedder = build_embedder_from_env()
    poll_seconds = float(os.environ.get("WORKER_POLL_SECONDS", "1.0"))

    with psycopg.connect(dsn, autocommit=False) as conn:
        while True:
            did_work = False
            for tenant_id in tenant_ids:
                res = process_next_job(conn, store, embedder, tenant_id=tenant_id)
                if res is not None:
                    did_work = True
                    print(json.dumps({"event": "indexed", "doc_id": res.doc_id,
                                      "version": res.version, "chunks": res.chunk_count}))
            if not did_work:
                time.sleep(poll_seconds)


if __name__ == "__main__":
    main()
