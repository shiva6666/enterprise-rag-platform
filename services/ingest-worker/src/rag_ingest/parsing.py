"""Page-aware parsing and Unicode normalization for PDF, DOCX, Markdown, HTML, and TXT."""

from __future__ import annotations

import io
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

from bs4 import BeautifulSoup, Tag
from docx import Document as DocxDocument
from docx.document import Document as DocxDocumentType
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader

_LIGATURES = str.maketrans(
    {
        "\ufb00": "ff",
        "\ufb01": "fi",
        "\ufb02": "fl",
        "\ufb03": "ffi",
        "\ufb04": "ffl",
        "\u00a0": " ",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
    }
)
_HYPHEN_WRAP_RE = re.compile(r"([A-Za-z])-\n([A-Za-z])")
_DIGITS_RE = re.compile(r"\d+")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")
_MULTI_BLANK_RE = re.compile(r"\n{3,}")


@dataclass(frozen=True, slots=True)
class ParsedPage:
    """Normalized text extracted from a single logical page (1-indexed)."""

    page_number: int
    text: str


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    """Structured parsed output persisted to object storage as `parsed.json`."""

    title: str | None
    mime_type: str
    pages: tuple[ParsedPage, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "title": self.title,
            "mime_type": self.mime_type,
            "pages": [{"page_number": p.page_number, "text": p.text} for p in self.pages],
        }


def normalize_text(raw: str) -> str:
    """Apply Unicode NFC, ligature repair, hyphen unwrap, and whitespace cleanup."""
    text = unicodedata.normalize("NFC", raw).translate(_LIGATURES)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _HYPHEN_WRAP_RE.sub(r"\1\2", text)
    lines = [_MULTI_SPACE_RE.sub(" ", line).rstrip() for line in text.split("\n")]
    return _MULTI_BLANK_RE.sub("\n\n", "\n".join(lines)).strip()


def _strip_repeated_headers_footers(pages: list[str]) -> list[str]:
    """Drop boilerplate lines appearing at top/bottom of >60% of multi-page PDFs."""
    if len(pages) < 3:
        return pages
    top_counts: Counter[str] = Counter()
    bottom_counts: Counter[str] = Counter()
    split_pages = [p.splitlines() for p in pages]
    for lines in split_pages:
        non_empty = [ln.strip() for ln in lines if ln.strip()]
        if not non_empty:
            continue
        top_counts[_DIGITS_RE.sub("#", non_empty[0])] += 1
        if len(non_empty) > 1:
            bottom_counts[_DIGITS_RE.sub("#", non_empty[-1])] += 1

    threshold = len(pages) * 0.6
    repeated_top = {k for k, v in top_counts.items() if v > threshold and k}
    repeated_bottom = {k for k, v in bottom_counts.items() if v > threshold and k}

    cleaned: list[str] = []
    for lines in split_pages:
        while lines and not lines[0].strip():
            lines.pop(0)
        if lines and _DIGITS_RE.sub("#", lines[0].strip()) in repeated_top:
            lines.pop(0)
        while lines and not lines[-1].strip():
            lines.pop()
        if lines and _DIGITS_RE.sub("#", lines[-1].strip()) in repeated_bottom:
            lines.pop()
        cleaned.append("\n".join(lines).strip())
    return cleaned


def parse_document(raw_bytes: bytes, *, mime_type: str, filename: str) -> ParsedDocument:
    """Dispatch document bytes to the appropriate layout-preserving parser."""
    if mime_type == "application/pdf":
        return _parse_pdf(raw_bytes, filename=filename)
    if mime_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
        return _parse_docx(raw_bytes, filename=filename)
    if mime_type == "text/html":
        return _parse_html(raw_bytes, filename=filename)
    if mime_type in ("text/markdown", "text/plain"):
        text = normalize_text(raw_bytes.decode("utf-8"))
        title = _infer_markdown_title(text) or filename
        return ParsedDocument(
            title=title,
            mime_type=mime_type,
            pages=(ParsedPage(page_number=1, text=text),) if text else (),
        )
    raise ValueError(f"Unsupported mime_type: {mime_type}")


def _infer_markdown_title(text: str) -> str | None:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip() or None
    return None


def _parse_pdf(raw_bytes: bytes, *, filename: str) -> ParsedDocument:
    reader = PdfReader(io.BytesIO(raw_bytes))
    raw_pages = [normalize_text(page.extract_text() or "") for page in reader.pages]
    stripped_pages = _strip_repeated_headers_footers(raw_pages)
    pages = tuple(
        ParsedPage(page_number=idx, text=text)
        for idx, text in enumerate(stripped_pages, start=1)
        if text
    )
    meta_title = None
    if reader.metadata and reader.metadata.title:
        candidate = str(reader.metadata.title).strip()
        meta_title = candidate or None
    return ParsedDocument(title=meta_title or filename, mime_type="application/pdf", pages=pages)


def _iter_docx_blocks(doc: DocxDocumentType) -> list[Paragraph | Table]:
    blocks: list[Paragraph | Table] = []
    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            blocks.append(Paragraph(child, doc))
        elif isinstance(child, CT_Tbl):
            blocks.append(Table(child, doc))
    return blocks


def _table_to_markdown(table: Table) -> str:
    rows = [
        [normalize_text(cell.text).replace("\n", " ") for cell in row.cells]
        for row in table.rows
    ]
    if not rows:
        return ""
    header = rows[0]
    sep = ["---"] * len(header)
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(sep) + " |",
    ]
    for row in rows[1:]:
        padded = row + [""] * max(0, len(header) - len(row))
        lines.append("| " + " | ".join(padded[: len(header)]) + " |")
    return "\n".join(lines)


def _parse_docx(raw_bytes: bytes, *, filename: str) -> ParsedDocument:
    doc = DocxDocument(io.BytesIO(raw_bytes))
    parts: list[str] = []
    for block in _iter_docx_blocks(doc):
        if isinstance(block, Paragraph):
            text = normalize_text(block.text)
            if not text:
                continue
            style_name = (block.style.name or "").lower() if block.style else ""
            if style_name.startswith("heading "):
                suffix = style_name.removeprefix("heading ").strip()
                level = int(suffix) if suffix.isdigit() else 1
                level = max(1, min(6, level))
                parts.append(f"{'#' * level} {text}")
            elif style_name == "title":
                parts.append(f"# {text}")
            else:
                parts.append(text)
        else:
            md_table = _table_to_markdown(block)
            if md_table:
                parts.append(md_table)

    full_text = normalize_text("\n\n".join(parts))
    title = (doc.core_properties.title or "").strip() or _infer_markdown_title(full_text)
    return ParsedDocument(
        title=title or filename,
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        pages=(ParsedPage(page_number=1, text=full_text),) if full_text else (),
    )


def _parse_html(raw_bytes: bytes, *, filename: str) -> ParsedDocument:
    soup = BeautifulSoup(raw_bytes.decode("utf-8"), "html.parser")
    for tag in soup.select("script, style, noscript, nav, footer, header, svg"):
        tag.decompose()

    title_tag = soup.find("title")
    title = normalize_text(title_tag.get_text(" ", strip=True)) if title_tag else None
    root: Tag | BeautifulSoup = soup.find("main") or soup.find("article") or soup.body or soup

    parts: list[str] = []
    for elem in root.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "pre", "table"]):
        if not isinstance(elem, Tag):
            continue
        if elem.name in {"p", "li"} and elem.find_parent("table") is not None:
            continue
        if elem.name == "table":
            rows = [
                [normalize_text(c.get_text(" ", strip=True)) for c in tr.find_all(["th", "td"])]
                for tr in elem.find_all("tr")
            ]
            rows = [r for r in rows if any(r)]
            if rows:
                header = rows[0]
                lines = [
                    "| " + " | ".join(header) + " |",
                    "| " + " | ".join(["---"] * len(header)) + " |",
                ]
                for row in rows[1:]:
                    padded = row + [""] * max(0, len(header) - len(row))
                    lines.append("| " + " | ".join(padded[: len(header)]) + " |")
                parts.append("\n".join(lines))
            continue

        text = normalize_text(elem.get_text(" ", strip=True))
        if not text:
            continue
        if elem.name.startswith("h"):
            level = int(elem.name[1])
            parts.append(f"{'#' * level} {text}")
        elif elem.name == "li":
            parts.append(f"- {text}")
        elif elem.name == "pre":
            parts.append(f"```\n{text}\n```")
        else:
            parts.append(text)

    full_text = normalize_text("\n\n".join(parts))
    return ParsedDocument(
        title=title or _infer_markdown_title(full_text) or filename,
        mime_type="text/html",
        pages=(ParsedPage(page_number=1, text=full_text),) if full_text else (),
    )
