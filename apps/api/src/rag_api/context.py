"""Context assembly: ACL defense-in-depth re-check, token budget, escaping & citation map."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

import psycopg

from rag_api.retrieval import RetrievedChunk
from rag_contracts import CitationRecord, TenantContext

_EVIDENCE_TAG_RE = re.compile(r"(<\s*/?\s*(?:evidence|source)\b)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class AssembledContext:
    evidence_block: str
    citation_map: dict[str, CitationRecord]
    used_tokens: int


def escape_evidence_delimiters(text: str) -> str:
    """Prevent retrieved documents from breaking out of `<evidence>` XML boundaries."""
    return _EVIDENCE_TAG_RE.sub(lambda m: m.group(1).replace("<", "&lt;"), text)


def _estimate_tokens(text: str) -> int:
    return max(1, math.ceil(len(text) / 4))


def authorize_chunks_authoritative(
    connection: psycopg.Connection[Any],
    context: TenantContext,
    chunks: list[RetrievedChunk],
) -> list[RetrievedChunk]:
    """Defense-in-depth re-check against authoritative `documents` rows right before prompting."""
    if not chunks:
        return []
    doc_ids = list({chunk.doc_id for chunk in chunks})
    with connection.transaction():
        connection.execute(
            "SELECT set_config('app.current_tenant_id', %s, true)",
            (context.tenant_id,),
        )
        rows = connection.execute(
            """
            SELECT doc_id, active_version
            FROM documents
            WHERE doc_id = ANY(%s)
              AND status = 'INDEXED'
              AND classification_rank <= %s
              AND (cardinality(acl) = 0 OR acl && %s::text[])
            """,
            (doc_ids, context.max_classification_rank, list(context.effective_principals)),
        ).fetchall()
    allowed = {(row[0], row[1]) for row in rows}
    return [chunk for chunk in chunks if (chunk.doc_id, chunk.doc_version) in allowed]


def build_evidence_context(
    chunks: list[RetrievedChunk],
    *,
    token_budget: int = 3500,
    max_chunks: int = 8,
) -> AssembledContext:
    """Pack up to `max_chunks` within `token_budget` and construct authoritative citation map."""
    citation_map: dict[str, CitationRecord] = {}
    source_xml_parts: list[str] = []
    used_tokens = 0

    for chunk in chunks[:max_chunks]:
        safe_body = escape_evidence_delimiters(chunk.text)
        marker = f"S{len(citation_map) + 1}"
        page_attr = f' page="{chunk.page_number}"' if chunk.page_number is not None else ""
        sec_attr = (
            f' section="{escape_evidence_delimiters(chunk.section_heading)}"'
            if chunk.section_heading
            else ""
        )
        updated_attr = f' updated="{chunk.updated_at[:10]}"' if chunk.updated_at else ""
        safe_title = escape_evidence_delimiters(chunk.title)
        xml_entry = (
            f'  <source id="{marker}" title="{safe_title}"'
            f"{sec_attr}{page_attr}{updated_attr}>\n"
            f"    {safe_body}\n"
            f"  </source>"
        )
        cost = _estimate_tokens(xml_entry)
        if source_xml_parts and used_tokens + cost > token_budget:
            break
        source_xml_parts.append(xml_entry)
        used_tokens += cost
        excerpt = chunk.text[:320].strip()
        if len(chunk.text) > 320:
            excerpt += "..."
        citation_map[marker] = CitationRecord(
            marker=marker,
            chunk_id=chunk.chunk_id,
            doc_id=chunk.doc_id,
            source_version=chunk.doc_version,
            title=chunk.title,
            excerpt=excerpt,
            section_heading=chunk.section_heading,
            page_number=chunk.page_number,
            updated_at=chunk.updated_at[:10] if chunk.updated_at else None,
            source_url=chunk.source_url,
        )

    evidence_block = (
        "<evidence>\n" + "\n".join(source_xml_parts) + "\n</evidence>"
        if source_xml_parts
        else "<evidence></evidence>"
    )
    return AssembledContext(
        evidence_block=evidence_block,
        citation_map=citation_map,
        used_tokens=used_tokens,
    )
