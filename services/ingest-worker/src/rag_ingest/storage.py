"""Object storage abstraction for SeaweedFS / S3 and in-memory test doubles."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


@runtime_checkable
class ObjectStore(Protocol):
    """Stores raw uploaded bytes and derived parsed JSON artifacts."""

    @property
    def bucket(self) -> str: ...

    def ensure_bucket(self) -> None: ...

    def put_bytes(self, key: str, data: bytes, *, content_type: str) -> str: ...

    def get_bytes(self, uri: str) -> bytes: ...


class S3ObjectStore:
    """S3-compatible object store configured for path-style addressing (SeaweedFS / MinIO)."""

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

    def get_bytes(self, uri: str) -> bytes:
        bucket, key = parse_s3_uri(uri)
        resp = self._client.get_object(Bucket=bucket, Key=key)
        return bytes(resp["Body"].read())


class InMemoryObjectStore:
    """Deterministic in-memory ObjectStore for unit tests without S3."""

    def __init__(self, bucket: str = "rag-documents") -> None:
        self._bucket = bucket
        self._objects: dict[str, bytes] = {}

    @property
    def bucket(self) -> str:
        return self._bucket

    def ensure_bucket(self) -> None:
        return

    def put_bytes(self, key: str, data: bytes, *, content_type: str) -> str:
        del content_type
        clean_key = key.lstrip("/")
        uri = f"s3://{self._bucket}/{clean_key}"
        self._objects[uri] = data
        return uri

    def get_bytes(self, uri: str) -> bytes:
        if uri not in self._objects:
            raise FileNotFoundError(f"Object not found: {uri}")
        return self._objects[uri]


def parse_s3_uri(uri: str) -> tuple[str, str]:
    if not uri.startswith("s3://"):
        raise ValueError(f"Expected s3:// URI, got {uri!r}")
    rest = uri[5:]
    bucket, sep, key = rest.partition("/")
    if not bucket or not sep or not key:
        raise ValueError(f"Malformed S3 URI: {uri!r}")
    return bucket, key
