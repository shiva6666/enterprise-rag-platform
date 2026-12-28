"""Minimal object storage wrapper for Plane 2 (`rag-api`) uploads."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


@runtime_checkable
class UploadObjectStore(Protocol):
    @property
    def bucket(self) -> str: ...

    def ensure_bucket(self) -> None: ...

    def put_bytes(self, key: str, data: bytes, *, content_type: str) -> str: ...


class S3UploadObjectStore:
    """Writes validated raw uploaded bytes to SeaweedFS / S3."""

    def __init__(
        self,
        *,
        endpoint_url: str,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        region: str = "us-east-1",
    ) -> None:
        self._bucket = bucket
        self._client: Any = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            region_name=region,
            config=Config(s3={"addressing_style": "path"}, signature_version="s3v4"),
        )

    @property
    def bucket(self) -> str:
        return self._bucket

    def ensure_bucket(self) -> None:
        try:
            self._client.head_bucket(Bucket=self._bucket)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in {"404", "NoSuchBucket", "NotFound"}:
                self._client.create_bucket(Bucket=self._bucket)
            else:
                raise

    def put_bytes(self, key: str, data: bytes, *, content_type: str) -> str:
        clean_key = key.lstrip("/")
        self._client.put_object(
            Bucket=self._bucket,
            Key=clean_key,
            Body=data,
            ContentType=content_type,
        )
        return f"s3://{self._bucket}/{clean_key}"


class InMemoryUploadObjectStore:
    def __init__(self, bucket: str = "rag-documents") -> None:
        self._bucket = bucket
        self.objects: dict[str, bytes] = {}

    @property
    def bucket(self) -> str:
        return self._bucket

    def ensure_bucket(self) -> None:
        return

    def put_bytes(self, key: str, data: bytes, *, content_type: str) -> str:
        del content_type
        uri = f"s3://{self._bucket}/{key.lstrip('/')}"
        self.objects[uri] = data
        return uri
