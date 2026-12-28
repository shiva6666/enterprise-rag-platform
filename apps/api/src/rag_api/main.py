"""FastAPI application entrypoint: health, dev auth, upload, document list, and SSE RAG chat."""

import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Annotated, Any

import httpx
import psycopg
import redis.asyncio as aioredis
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from rag_api import TenantScopedRepository
from rag_api.auth import AuthError, mint_dev_jwt, verify_bearer_token
from rag_api.citations import validate_citations
from rag_api.config import Settings
from rag_api.context import authorize_chunks_authoritative, build_evidence_context
from rag_api.embeddings import build_query_embedder
from rag_api.llm import (
    ABSTENTION_MESSAGE,
    SYSTEM_PROMPT,
    EgressBlockedError,
    LLMProvider,
    build_llm_provider,
)
from rag_api.object_store import S3UploadObjectStore, UploadObjectStore
from rag_api.retrieval import dense_retrieve
from rag_contracts import (
    Classification,
    DocumentStatus,
    EmbeddingProvider,
    FileValidationError,
    TenantContext,
    canonicalize_acl,
    compute_acl_hash,
    make_doc_id,
    validate_upload,
)


class DevTokenRequest(BaseModel):
    tenant_id: str = Field(min_length=1)
    user_id: str = Field(min_length=1)
    groups: list[str] = Field(default_factory=list)
    roles: list[str] = Field(default_factory=lambda: ["reader"])
    max_classification: Classification = Classification.INTERNAL


class ChatRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=8, ge=1, le=20)
    conversation_id: str | None = None


def _sse_event(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _check_postgres_dsn(dsn: str) -> dict[str, Any]:
    if not dsn:
        return {"ok": False, "error": "DATABASE_URL_APP not configured"}
    with psycopg.connect(dsn, connect_timeout=3) as conn:
        ext_ver = conn.execute(
            "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
        ).fetchone()
        role = conn.execute(
            "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
    if not ext_ver:
        return {"ok": False, "error": "pgvector extension missing"}
    if role is None or role[1] or role[2]:
        return {"ok": False, "error": "runtime role must not bypass RLS"}
    return {"ok": True, "pgvector": ext_ver[0], "role": role[0]}


async def _check_redis(client: aioredis.Redis | None) -> dict[str, Any]:
    if client is None:
        return {"ok": False, "error": "REDIS_URL not configured"}
    return {"ok": bool(await client.ping())}


async def _check_http(url: str) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=2.0) as client:
        resp = await client.get(url)
        return {"ok": resp.status_code == 200, "status": resp.status_code}


def _write_audit_event(
    conn: psycopg.Connection[Any],
    ctx: TenantContext,
    *,
    event_type: str,
    decision: str,
    resource_ids: list[str],
    metadata: dict[str, Any] | None = None,
) -> None:
    """Append privacy-safe audit log row (IDs & scores ONLY — never restricted text!)."""
    with conn.transaction():
        conn.execute(
            "SELECT set_config('app.current_tenant_id', %s, true)",
            (ctx.tenant_id,),
        )
        conn.execute(
            """
            INSERT INTO audit_events (
                tenant_id, trace_id, actor_user_id, event_type, resource_ids, decision, metadata
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
            """,
            (
                ctx.tenant_id,
                ctx.trace_id,
                ctx.user_id,
                event_type,
                resource_ids,
                decision,
                json.dumps(metadata or {}),
            ),
        )


def _check_egress_allowed(
    conn: psycopg.Connection[Any],
    ctx: TenantContext,
    llm: LLMProvider,
) -> None:
    """Fail-closed ADR-0006 egress gate before calling any external LLM provider."""
    if not llm.is_external:
        return
    with conn.transaction():
        conn.execute(
            "SELECT set_config('app.current_tenant_id', %s, true)",
            (ctx.tenant_id,),
        )
        row = conn.execute(
            "SELECT allow_external_llm FROM tenants WHERE tenant_id = %s",
            (ctx.tenant_id,),
        ).fetchone()
    if row is None or not bool(row[0]):
        _write_audit_event(
            conn,
            ctx,
            event_type="EGRESS_BLOCK",
            decision="DENY",
            resource_ids=[],
            metadata={"reason": "allow_external_llm is false or missing"},
        )
        raise EgressBlockedError("Tenant policy forbids sending retrieved content to external LLM")


def create_app(
    settings: Settings | None = None,
    *,
    object_store: UploadObjectStore | None = None,
    embedder: EmbeddingProvider | None = None,
    llm_provider: LLMProvider | None = None,
) -> FastAPI:
    cfg = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        redis_client = (
            aioredis.from_url(cfg.redis_url, decode_responses=True) if cfg.redis_url else None
        )
        store = object_store
        if store is None and cfg.s3_endpoint_url:
            store = S3UploadObjectStore(
                endpoint_url=cfg.s3_endpoint_url,
                bucket=cfg.s3_bucket,
                access_key_id=cfg.s3_access_key_id,
                secret_access_key=cfg.s3_secret_access_key,
                region=cfg.s3_region,
            )
        app.state.settings = cfg
        app.state.redis = redis_client
        app.state.object_store = store
        app.state.embedder = embedder or build_query_embedder(
            base_url=cfg.embedding_base_url,
            api_key=cfg.embedding_api_key,
            model_name=cfg.embedding_model,
            model_version=cfg.embedding_model_version,
        )
        app.state.llm = llm_provider or build_llm_provider(
            base_url=cfg.llm_base_url,
            api_key=cfg.llm_api_key,
            model=cfg.llm_model,
        )
        try:
            yield
        finally:
            if redis_client is not None:
                await redis_client.aclose()

    app = FastAPI(title="Enterprise RAG Platform API", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(cfg.cors_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def get_tenant_context(request: Request) -> TenantContext:
        try:
            return verify_bearer_token(
                request.headers.get("authorization"),
                secret=cfg.jwt_secret,
            )
        except AuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

    @app.get("/health/live")
    async def health_live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    async def health_ready(request: Request, response: Response) -> dict[str, Any]:
        checks: dict[str, dict[str, Any]] = {}
        try:
            checks["postgres"] = _check_postgres_dsn(cfg.database_url_app)
        except Exception as exc:
            checks["postgres"] = {"ok": False, "error": str(exc)}
        for name, coro in (
            ("redis", _check_redis(request.app.state.redis)),
            ("object_store", _check_http(cfg.seaweedfs_master_url)),
            ("otel_collector", _check_http(cfg.otel_health_url)),
        ):
            try:
                checks[name] = await coro
            except Exception as exc:
                checks[name] = {"ok": False, "error": str(exc)}
        all_ok = all(item["ok"] for item in checks.values())
        if not all_ok:
            response.status_code = 503
        return {"status": "ready" if all_ok else "degraded", "checks": checks}

    @app.post("/v1/auth/dev-token")
    async def issue_dev_token(body: DevTokenRequest) -> dict[str, Any]:
        if not cfg.allow_dev_token_endpoint:
            raise HTTPException(status_code=404, detail="Not found")
        token = mint_dev_jwt(
            secret=cfg.jwt_secret,
            tenant_id=body.tenant_id,
            user_id=body.user_id,
            groups=body.groups,
            roles=body.roles,
            max_classification=body.max_classification,
        )
        return {"access_token": token, "token_type": "bearer"}

    @app.get("/v1/documents")
    async def list_documents(
        ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    ) -> dict[str, Any]:
        with psycopg.connect(cfg.database_url_app) as conn:
            repo = TenantScopedRepository(conn)
            docs = repo.list(ctx)
        return {"documents": list(docs)}

    @app.post("/v1/documents/upload", status_code=202)
    async def upload_document(
        request: Request,
        ctx: Annotated[TenantContext, Depends(get_tenant_context)],
        file: Annotated[UploadFile, File()],
        title: Annotated[str | None, Form()] = None,
        acl: Annotated[str, Form()] = "",
        classification: Annotated[str, Form()] = Classification.INTERNAL.value,
        source_id: Annotated[str, Form()] = "upload-default",
        version: Annotated[str, Form()] = "v1",
    ) -> dict[str, Any]:
        raw_bytes = await file.read()
        try:
            validated = validate_upload(file.filename or "", raw_bytes)
        except FileValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        try:
            parsed_cls = Classification(classification)
            acl_items = [item.strip() for item in acl.split(",") if item.strip()]
            canon_acl = canonicalize_acl(acl_items)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        acl_hash = compute_acl_hash(canon_acl)
        doc_id = make_doc_id(ctx.tenant_id, source_id, validated.filename)
        resolved_title = (title or validated.filename).strip()
        raw_key = f"{ctx.tenant_id}/{doc_id}/{version}/raw{validated.extension}"

        store: UploadObjectStore | None = request.app.state.object_store
        if store is None:
            raise HTTPException(status_code=503, detail="Object store unavailable")
        store.ensure_bucket()
        raw_uri = store.put_bytes(raw_key, raw_bytes, content_type=validated.mime_type)

        with psycopg.connect(cfg.database_url_app) as conn, conn.transaction():
            conn.execute(
                "SELECT set_config('app.current_tenant_id', %s, true)",
                (ctx.tenant_id,),
            )
            conn.execute(
                """
                INSERT INTO sources (source_id, tenant_id, source_system, display_name, secret_ref)
                VALUES (%s, %s, 'upload', %s, 'local/upload')
                ON CONFLICT (tenant_id, source_id) DO NOTHING
                """,
                (source_id, ctx.tenant_id, source_id),
            )
            conn.execute(
                """
                INSERT INTO documents (
                    doc_id, tenant_id, source_id, external_source_id,
                    title, status, classification, acl, acl_hash, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, now())
                ON CONFLICT (tenant_id, doc_id) DO UPDATE SET
                    title = EXCLUDED.title,
                    classification = EXCLUDED.classification,
                    acl = EXCLUDED.acl,
                    acl_hash = EXCLUDED.acl_hash,
                    updated_at = now()
                """,
                (
                    doc_id,
                    ctx.tenant_id,
                    source_id,
                    validated.filename,
                    resolved_title,
                    DocumentStatus.DISCOVERED.value,
                    parsed_cls.value,
                    list(canon_acl),
                    acl_hash,
                ),
            )
            conn.execute(
                """
                INSERT INTO document_versions (
                    doc_id, version, tenant_id, content_hash, mime_type,
                    byte_size, raw_object_uri, status
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (tenant_id, doc_id, version) DO UPDATE SET
                    content_hash = EXCLUDED.content_hash,
                    mime_type = EXCLUDED.mime_type,
                    byte_size = EXCLUDED.byte_size,
                    raw_object_uri = EXCLUDED.raw_object_uri,
                    status = EXCLUDED.status
                """,
                (
                    doc_id,
                    version,
                    ctx.tenant_id,
                    validated.content_hash,
                    validated.mime_type,
                    validated.byte_size,
                    raw_uri,
                    DocumentStatus.DISCOVERED.value,
                ),
            )
            idempotency_key = f"{doc_id}:{version}:{validated.content_hash}"
            job_row = conn.execute(
                """
                INSERT INTO ingestion_jobs (
                    tenant_id, doc_id, version, stage, status, idempotency_key
                )
                VALUES (%s, %s, %s, 'DISCOVERED', 'QUEUED', %s)
                ON CONFLICT (tenant_id, idempotency_key) DO UPDATE SET
                    updated_at = now()
                RETURNING job_id
                """,
                (ctx.tenant_id, doc_id, version, idempotency_key),
            ).fetchone()

        return {
            "doc_id": doc_id,
            "version": version,
            "job_id": str(job_row[0]) if job_row else None,
            "raw_object_uri": raw_uri,
            "content_hash": validated.content_hash,
            "status": "QUEUED",
        }

    def _prepare_chat(
        request: Request, ctx: TenantContext, body: ChatRequest
    ) -> tuple[list[str], str, dict[str, Any], list[str]]:
        embedder_svc: EmbeddingProvider = request.app.state.embedder
        with psycopg.connect(cfg.database_url_app) as conn:
            candidates = dense_retrieve(conn, embedder_svc, ctx, body.query, top_k=body.top_k)
            authorized = authorize_chunks_authoritative(conn, ctx, candidates)
        assembled = build_evidence_context(authorized, max_chunks=body.top_k)
        chunk_ids = [c.chunk_id for c in authorized[: len(assembled.citation_map)]]
        user_prompt = (
            f"<question>{body.query}</question>\n\n{assembled.evidence_block}"
        )
        return chunk_ids, user_prompt, assembled.citation_map, [c.doc_id for c in authorized]

    @app.post("/v1/chat")
    async def chat_once(
        request: Request,
        body: ChatRequest,
        ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    ) -> dict[str, Any]:
        started = time.perf_counter()
        llm: LLMProvider = request.app.state.llm
        chunk_ids, user_prompt, citation_map, doc_ids = _prepare_chat(request, ctx, body)

        if not citation_map:
            with psycopg.connect(cfg.database_url_app) as conn:
                _write_audit_event(
                    conn, ctx, event_type="QUERY", decision="ALLOW",
                    resource_ids=[], metadata={"result": "abstention", "chunk_count": 0},
                )
            return {
                "trace_id": ctx.trace_id,
                "answer": ABSTENTION_MESSAGE,
                "citations": [],
                "stripped_invalid_markers": [],
                "finish_reason": "abstention",
            }

        with psycopg.connect(cfg.database_url_app) as conn:
            try:
                _check_egress_allowed(conn, ctx, llm)
            except EgressBlockedError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc

        parts = [tok async for tok in llm.stream(system_prompt=SYSTEM_PROMPT,
                                                user_prompt=user_prompt)]
        validated = validate_citations("".join(parts), citation_map)

        with psycopg.connect(cfg.database_url_app) as conn:
            _write_audit_event(
                conn, ctx, event_type="QUERY", decision="ALLOW",
                resource_ids=sorted(set(doc_ids)),
                metadata={
                    "chunk_ids": chunk_ids,
                    "stripped_invalid_markers": validated.stripped_invalid_markers,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )
        return {
            "trace_id": ctx.trace_id,
            "answer": validated.cleaned_text,
            "citations": [asdict(c) for c in validated.valid_citations],
            "stripped_invalid_markers": validated.stripped_invalid_markers,
            "finish_reason": "stop",
        }

    @app.post("/v1/chat/stream")
    async def chat_stream(
        request: Request,
        body: ChatRequest,
        ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    ) -> StreamingResponse:
        llm: LLMProvider = request.app.state.llm
        chunk_ids, user_prompt, citation_map, doc_ids = _prepare_chat(request, ctx, body)

        if citation_map:
            with psycopg.connect(cfg.database_url_app) as conn:
                try:
                    _check_egress_allowed(conn, ctx, llm)
                except EgressBlockedError as exc:
                    raise HTTPException(status_code=403, detail=str(exc)) from exc

        async def event_stream() -> AsyncIterator[str]:
            started = time.perf_counter()
            yield _sse_event(
                "meta",
                {
                    "trace_id": ctx.trace_id,
                    "candidate_count": len(citation_map),
                },
            )
            if not citation_map:
                yield _sse_event("token", {"delta": ABSTENTION_MESSAGE})
                yield _sse_event(
                    "citations", {"citations": [], "stripped_invalid_markers": []}
                )
                with psycopg.connect(cfg.database_url_app) as conn:
                    _write_audit_event(
                        conn, ctx, event_type="QUERY", decision="ALLOW",
                        resource_ids=[], metadata={"result": "abstention"},
                    )
                yield _sse_event(
                    "done",
                    {
                        "finish_reason": "abstention",
                        "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                    },
                )
                return

            collected: list[str] = []
            async for delta in llm.stream(system_prompt=SYSTEM_PROMPT, user_prompt=user_prompt):
                collected.append(delta)
                yield _sse_event("token", {"delta": delta})

            validated = validate_citations("".join(collected), citation_map)
            yield _sse_event(
                "citations",
                {
                    "citations": [asdict(c) for c in validated.valid_citations],
                    "stripped_invalid_markers": validated.stripped_invalid_markers,
                    "validated_answer": validated.cleaned_text,
                },
            )
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            with psycopg.connect(cfg.database_url_app) as conn:
                _write_audit_event(
                    conn, ctx, event_type="QUERY", decision="ALLOW",
                    resource_ids=sorted(set(doc_ids)),
                    metadata={
                        "chunk_ids": chunk_ids,
                        "stripped_invalid_markers": validated.stripped_invalid_markers,
                        "latency_ms": latency_ms,
                    },
                )
            yield _sse_event("done", {"finish_reason": "stop", "latency_ms": latency_ms})

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app


app = create_app()
