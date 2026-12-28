"""Pure-stdlib file validation: magic bytes, extension cross-check, size & zip-bomb guards.

Shared by both `rag-api` (upload gate) and `rag-ingest` (worker re-validation defense
in depth) with zero third-party dependencies.
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass
from pathlib import Path

from rag_contracts.ids import compute_content_hash

DEFAULT_MAX_FILE_BYTES = 25 * 1024 * 1024  # 25 MiB
MAX_ZIP_ENTRIES = 2_000
MAX_ZIP_UNCOMPRESSED_BYTES = 100 * 1024 * 1024  # 100 MiB
MAX_ZIP_COMPRESSION_RATIO = 100

SUPPORTED_EXTENSIONS: dict[str, str] = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
    ".html": "text/html",
    ".htm": "text/html",
}

_HTML_MARKERS = (b"<!doctype html", b"<html", b"<head", b"<body", b"<article", b"<main")
_BINARY_DISALLOWED_SIGNATURES = (
    b"\x7fELF",  # ELF executable
    b"MZ",  # PE / Windows executable
    b"\xca\xfe\xba\xbe",  # Mach-O / Java class
    b"\xcf\xfa\xed\xfe",  # Mach-O 64-bit
    b"#!/",  # shell script
)


class FileValidationError(ValueError):
    """Raised when uploaded bytes fail type, size, or archive-safety validation."""


@dataclass(frozen=True, slots=True)
class ValidatedFile:
    """Result of validating an uploaded document before parsing or persistence."""

    filename: str
    extension: str
    mime_type: str
    byte_size: int
    content_hash: str


def validate_upload(
    filename: str,
    raw_bytes: bytes,
    *,
    max_bytes: int = DEFAULT_MAX_FILE_BYTES,
) -> ValidatedFile:
    """Validate file size, magic bytes, extension consistency, and archive safety."""
    if not filename or not filename.strip():
        raise FileValidationError("Filename must be non-empty")
    safe_name = Path(filename).name
    ext = Path(safe_name).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise FileValidationError(
            f"Unsupported file extension {ext!r}; allowed: {sorted(SUPPORTED_EXTENSIONS)}"
        )

    byte_size = len(raw_bytes)
    if byte_size == 0:
        raise FileValidationError("File is empty")
    if byte_size > max_bytes:
        raise FileValidationError(f"File exceeds max size of {max_bytes} bytes")

    detected_mime = _detect_mime(raw_bytes, ext)
    expected_mime = SUPPORTED_EXTENSIONS[ext]
    if detected_mime != expected_mime:
        raise FileValidationError(
            f"File content ({detected_mime}) does not match extension {ext!r} ({expected_mime})"
        )

    return ValidatedFile(
        filename=safe_name,
        extension=ext,
        mime_type=detected_mime,
        byte_size=byte_size,
        content_hash=compute_content_hash(raw_bytes),
    )


def _detect_mime(raw_bytes: bytes, ext: str) -> str:
    head = raw_bytes[:1024]
    stripped_head = head.lstrip()

    for sig in _BINARY_DISALLOWED_SIGNATURES:
        if stripped_head.startswith(sig):
            raise FileValidationError("Executable or script payloads are rejected")

    # PDF magic bytes (PDF spec allows leading whitespace/BOM before %PDF- in first 1024 bytes).
    if b"%PDF-" in head:
        if ext != ".pdf":
            return "application/pdf"
        return "application/pdf"

    # ZIP / DOCX container checks + zip-bomb protection.
    if raw_bytes[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"):
        _validate_docx_archive(raw_bytes)
        return SUPPORTED_EXTENSIONS[".docx"]

    # Reject arbitrary binary data for text-based formats.
    if b"\x00" in raw_bytes[:4096]:
        raise FileValidationError("Binary payload detected for non-binary extension")

    try:
        raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FileValidationError("Text documents must be valid UTF-8") from exc

    lower_head = stripped_head.lower()
    if ext in (".html", ".htm"):
        if any(marker in lower_head for marker in _HTML_MARKERS) or (
            b"<" in lower_head and b">" in lower_head
        ):
            return "text/html"
        raise FileValidationError("HTML file does not contain recognizable HTML markup")

    if ext in (".md", ".markdown"):
        return "text/markdown"
    if ext == ".txt":
        return "text/plain"

    raise FileValidationError(f"Magic bytes did not match expected format for {ext!r}")


def _validate_docx_archive(raw_bytes: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise FileValidationError("DOCX archive exceeds maximum entry count")
            total_uncompressed = 0
            names = set()
            for info in infos:
                names.add(info.filename)
                total_uncompressed += info.file_size
                if total_uncompressed > MAX_ZIP_UNCOMPRESSED_BYTES:
                    raise FileValidationError("DOCX archive exceeds maximum uncompressed size")
                if info.compress_size > 0 and (
                    info.file_size / info.compress_size > MAX_ZIP_COMPRESSION_RATIO
                ):
                    raise FileValidationError("DOCX archive compression ratio exceeds safe limit")
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise FileValidationError("ZIP archive is not a valid DOCX document")
    except zipfile.BadZipFile as exc:
        raise FileValidationError("Corrupt DOCX/ZIP archive") from exc
