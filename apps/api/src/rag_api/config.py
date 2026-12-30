"""Environment-driven settings for Plane 2 (`rag-api`)."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Settings:
    database_url_app: str
    redis_url: str
    s3_endpoint_url: str
    s3_bucket: str
    s3_region: str
    s3_access_key_id: str
    s3_secret_access_key: str
    seaweedfs_master_url: str
    otel_health_url: str
    jwt_secret: str
    allow_dev_token_endpoint: bool
    embedding_base_url: str
    embedding_api_key: str
    embedding_model: str
    embedding_model_version: str
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    cors_origins: tuple[str, ...]

    @classmethod
    def from_env(cls) -> Settings:
        master_port = os.environ.get("SEAWEEDFS_MASTER_PORT", "9333")
        otel_port = os.environ.get("OTEL_HEALTH_PORT", "13133")
        raw_origins = os.environ.get(
            "CORS_ORIGINS", "http://127.0.0.1:3000,http://localhost:3000"
        )
        return cls(
            database_url_app=os.environ.get("DATABASE_URL_APP", ""),
            redis_url=os.environ.get("REDIS_URL", ""),
            s3_endpoint_url=os.environ.get("S3_ENDPOINT_URL", "http://127.0.0.1:8333"),
            s3_bucket=os.environ.get("S3_BUCKET", "rag-documents"),
            s3_region=os.environ.get("S3_REGION", "us-east-1"),
            s3_access_key_id=os.environ.get("S3_ACCESS_KEY_ID", "localdev_access_key"),
            s3_secret_access_key=os.environ.get(
                "S3_SECRET_ACCESS_KEY", "localdev_secret_key_change_me"
            ),
            seaweedfs_master_url=os.environ.get(
                "SEAWEEDFS_MASTER_URL", f"http://127.0.0.1:{master_port}/cluster/status"
            ),
            otel_health_url=os.environ.get("OTEL_HEALTH_URL", f"http://127.0.0.1:{otel_port}/"),
            jwt_secret=os.environ.get("DEV_JWT_SECRET", "localdev-insecure-jwt-secret-change-me"),
            allow_dev_token_endpoint=os.environ.get(
                "ALLOW_DEV_TOKEN_ENDPOINT", "true"
            ).lower()
            == "true",
            embedding_base_url=os.environ.get("EMBEDDING_BASE_URL", "").strip(),
            embedding_api_key=os.environ.get("EMBEDDING_API_KEY", "").strip(),
            embedding_model=os.environ.get("EMBEDDING_MODEL", "deterministic-hash"),
            embedding_model_version=os.environ.get("EMBEDDING_MODEL_VERSION", "v1"),
            llm_base_url=os.environ.get("LLM_BASE_URL", "").strip(),
            llm_api_key=os.environ.get("LLM_API_KEY", "").strip(),
            llm_model=os.environ.get("LLM_MODEL", "gpt-4o-mini"),
            cors_origins=tuple(o.strip() for o in raw_origins.split(",") if o.strip()),
        )
