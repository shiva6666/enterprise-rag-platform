"""Strict citation validator stripping phantom `[S#]` markers not in `citation_map`."""

from __future__ import annotations

import re
from dataclasses import dataclass

from rag_contracts import CitationRecord

_CITATION_MARKER_RE = re.compile(r"\[(S\d+)\]")


@dataclass(frozen=True, slots=True)
class CitationValidationResult:
    cleaned_text: str
    valid_citations: list[CitationRecord]
    stripped_invalid_markers: list[str]


def validate_citations(
    text: str,
    citation_map: dict[str, CitationRecord],
) -> CitationValidationResult:
    """Remove any `[S#]` marker invented by the LLM that is absent from `citation_map`."""
    stripped: list[str] = []
    seen_valid: dict[str, CitationRecord] = {}

    def _replace(match: re.Match[str]) -> str:
        marker = match.group(1)
        record = citation_map.get(marker)
        if record is None:
            if marker not in stripped:
                stripped.append(marker)
            return ""
        if marker not in seen_valid:
            seen_valid[marker] = record
        return f"[{marker}]"

    cleaned = _CITATION_MARKER_RE.sub(_replace, text)
    # Clean stray double spaces left by stripped markers without destroying newlines.
    cleaned = re.sub(r" {2,}", " ", cleaned)
    cleaned = re.sub(r" +([.,;:!?])", r"\1", cleaned)
    return CitationValidationResult(
        cleaned_text=cleaned.strip(),
        valid_citations=list(seen_valid.values()),
        stripped_invalid_markers=stripped,
    )
