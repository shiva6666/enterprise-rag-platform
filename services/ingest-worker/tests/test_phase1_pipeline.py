from __future__ import annotations

import io
import zipfile
from collections.abc import Sequence

import httpx
import pytest
from docx import Document as DocxDocument

from rag_contracts import (
    DeterministicHashEmbeddingProvider,
    FileValidationError,
    validate_upload,
)
from rag_ingest import batch_embed, normalize_text, parse_document


def make_minimal_pdf(text: str) -> bytes:
    """Build a valid single-page PDF containing `text` without external writer deps."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"\nendstream\nendobj\n"
        ),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(out)


def make_minimal_docx(heading: str, body: str) -> bytes:
    doc = DocxDocument()
    doc.core_properties.title = heading
    doc.add_heading(heading, level=1)
    doc.add_paragraph(body)
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Region"
    table.cell(0, 1).text = "Cap"
    table.cell(1, 0).text = "EMEA"
    table.cell(1, 1).text = "200 EUR"
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_validate_upload_rejects_spoofed_and_unsafe_files() -> None:
    # HTML disguised as PDF
    with pytest.raises(FileValidationError, match="did not match"):
        validate_upload("report.pdf", b"<html><body>fake</body></html>")

    # Executable signature
    with pytest.raises(FileValidationError, match="Executable"):
        validate_upload("notes.txt", b"\x7fELF\x02\x01\x01\x00")

    # Empty file
    with pytest.raises(FileValidationError, match="empty"):
        validate_upload("empty.md", b"")

    # Oversized file
    with pytest.raises(FileValidationError, match="max size"):
        validate_upload("big.md", b"a" * 100, max_bytes=10)

    # Arbitrary ZIP masquerading as DOCX
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("hello.txt", "not a docx")
    with pytest.raises(FileValidationError, match="not a valid DOCX"):
        validate_upload("fake.docx", buf.getvalue())

    # Valid PDF passes
    pdf_bytes = make_minimal_pdf("Runbook page one.")
    ok = validate_upload("runbook.pdf", pdf_bytes)
    assert ok.mime_type == "application/pdf"
    assert ok.content_hash.startswith("sha256:")


def test_parse_pdf_docx_html_and_normalize_unicode() -> None:
    assert normalize_text("re-\nimbursement  ﬁle\u00a0e\u0301") == "reimbursement file é"

    pdf_doc = parse_document(
        make_minimal_pdf("Kubernetes pod restart procedure."),
        mime_type="application/pdf",
        filename="k8s.pdf",
    )
    assert pdf_doc.pages[0].page_number == 1
    assert "Kubernetes pod restart procedure." in pdf_doc.pages[0].text

    docx_doc = parse_document(
        make_minimal_docx("Travel Policy", "Employees may book standard hotels."),
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename="travel.docx",
    )
    assert "# Travel Policy" in docx_doc.pages[0].text
    assert "| Region | Cap |" in docx_doc.pages[0].text

    html_doc = parse_document(
        b"<html><head><title>FAQ</title><script>evil()</script></head>"
        b"<body><nav>Menu</nav><main><h1>Auth FAQ</h1><p>Use SSO tokens.</p></main></body></html>",
        mime_type="text/html",
        filename="faq.html",
    )
    assert html_doc.title == "FAQ"
    assert "evil()" not in html_doc.pages[0].text
    assert "Menu" not in html_doc.pages[0].text
    assert "# Auth FAQ" in html_doc.pages[0].text


def test_batch_embed_retries_on_429_and_enforces_dimension() -> None:
    calls = 0
    base = DeterministicHashEmbeddingProvider()

    class FlakyEmbedder:
        model_name = base.model_name
        model_version = base.model_version
        dimensions = base.dimensions

        def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
            nonlocal calls
            calls += 1
            if calls == 1:
                req = httpx.Request("POST", "https://example.test/embeddings")
                resp = httpx.Response(429, request=req)
                raise httpx.HTTPStatusError("rate limited", request=req, response=resp)
            return base.embed_documents(texts)

        def embed_query(self, text: str) -> list[float]:
            return base.embed_query(text)

    vecs = batch_embed(FlakyEmbedder(), ["a", "b", "c"], batch_size=2, base_delay_seconds=0.001)
    assert len(vecs) == 3
    assert calls == 3  # 1 failed attempt + 2 successful batches
    assert all(len(v) == 1024 for v in vecs)

    class WrongDimEmbedder:
        model_name = "bad"
        model_version = "v1"
        dimensions = 1024

        def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
            return [[0.1, 0.2] for _ in texts]

        def embed_query(self, text: str) -> list[float]:
            return [0.1, 0.2]

    with pytest.raises(RuntimeError, match="dimension mismatch"):
        batch_embed(WrongDimEmbedder(), ["hello"])
