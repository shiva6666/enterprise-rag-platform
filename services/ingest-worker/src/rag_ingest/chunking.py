"""Structure-aware Markdown chunking with heading context and local overlap."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_ATX_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


@dataclass(frozen=True, slots=True)
class MarkdownChunk:
    """A pure chunking result that does not require a database or tenant state."""

    chunk_index: int
    text: str
    section_heading: str | None
    heading_path: tuple[str, ...]
    char_start: int
    char_end: int

    @property
    def heading(self) -> str | None:
        """Backward-friendly alias for the leaf section heading."""
        return self.section_heading


@dataclass(slots=True)
class _Block:
    text: str
    char_start: int
    char_end: int


@dataclass(slots=True)
class _Section:
    headings: tuple[tuple[int, str], ...]
    blocks: list[_Block]


def chunk_markdown(
    markdown: str,
    *,
    max_chars: int = 1800,
    overlap_chars: int = 180,
) -> tuple[MarkdownChunk, ...]:
    """Chunk Markdown while retaining heading context.

    ``max_chars`` and ``overlap_chars`` are deliberately character-based until
    the active embedding tokenizer is introduced. Blocks separated by blank
    lines are packed within the same heading section. Only an oversized block
    receives overlap; moving to a new heading or unrelated paragraph starts a
    clean chunk.
    """
    if not isinstance(markdown, str):
        raise TypeError("markdown must be a string")
    if max_chars < 1:
        raise ValueError("max_chars must be positive")
    if overlap_chars < 0 or overlap_chars >= max_chars:
        raise ValueError("overlap_chars must be between 0 and max_chars - 1")
    if not markdown.strip():
        return ()

    source = markdown.replace("\r\n", "\n").replace("\r", "\n")
    sections = _parse_sections(source)
    chunks: list[MarkdownChunk] = []

    for section in sections:
        heading_path = tuple(title for _, title in section.headings)
        heading_prefix = _heading_prefix(section.headings)
        separator_size = 2 if heading_prefix else 0
        available_chars = max_chars - len(heading_prefix) - separator_size
        if available_chars < 1:
            raise ValueError("max_chars is too small for the heading context")

        effective_overlap = min(overlap_chars, max(0, available_chars // 2))
        current_blocks: list[_Block] = []
        current_size = 0

        def flush_current(
            *,
            section_heading_prefix: str = heading_prefix,
            section_heading_path: tuple[str, ...] = heading_path,
        ) -> None:
            nonlocal current_blocks, current_size
            if not current_blocks:
                return
            body = "\n\n".join(block.text for block in current_blocks)
            chunks.append(
                _make_chunk(
                    chunk_index=len(chunks),
                    body=body,
                    heading_prefix=section_heading_prefix,
                    heading_path=section_heading_path,
                    char_start=current_blocks[0].char_start,
                    char_end=current_blocks[-1].char_end,
                )
            )
            current_blocks = []
            current_size = 0

        for block in section.blocks:
            if len(block.text) > available_chars:
                flush_current()
                for piece, relative_start, relative_end in _split_long_text(
                    block.text,
                    max_chars=available_chars,
                    overlap_chars=effective_overlap,
                ):
                    chunks.append(
                        _make_chunk(
                            chunk_index=len(chunks),
                            body=piece,
                            heading_prefix=heading_prefix,
                            heading_path=heading_path,
                            char_start=block.char_start + relative_start,
                            char_end=block.char_start + relative_end,
                        )
                    )
                continue

            proposed_size = len(block.text) + (2 if current_blocks else 0)
            if current_size + proposed_size > available_chars:
                flush_current()
            current_blocks.append(block)
            current_size += len(block.text) + (2 if len(current_blocks) > 1 else 0)

        flush_current()

    return tuple(chunks)


def chunk_markdown_file(
    path: str | Path,
    *,
    max_chars: int = 1800,
    overlap_chars: int = 180,
    encoding: str = "utf-8",
) -> tuple[MarkdownChunk, ...]:
    """Read and chunk a Markdown file without database or network access."""
    return chunk_markdown(
        Path(path).read_text(encoding=encoding),
        max_chars=max_chars,
        overlap_chars=overlap_chars,
    )


def _parse_sections(source: str) -> list[_Section]:
    sections = [_Section(headings=(), blocks=[])]
    headings: list[tuple[int, str]] = []
    block_lines: list[str] = []
    block_start: int | None = None
    offset = 0
    in_fence: tuple[str, int] | None = None

    def flush_block() -> None:
        nonlocal block_lines, block_start
        if not block_lines or block_start is None:
            return
        raw = "".join(block_lines)
        text = raw.strip()
        if text:
            leading = len(raw) - len(raw.lstrip())
            trailing = len(raw) - len(raw.rstrip())
            sections[-1].blocks.append(
                _Block(
                    text=text,
                    char_start=block_start + leading,
                    char_end=block_start + len(raw) - trailing,
                )
            )
        block_lines = []
        block_start = None

    lines = source.splitlines(keepends=True)
    for raw_line in lines:
        line = raw_line.rstrip("\n")
        if in_fence is not None:
            if re.match(rf"^ {{0,3}}{in_fence[0]}{{{in_fence[1]},}}[ \t]*$", line):
                in_fence = None
            if block_start is None:
                block_start = offset
            block_lines.append(raw_line)
            offset += len(raw_line)
            if in_fence is None:
                flush_block()
            continue

        fence = _FENCE.match(line)
        if fence:
            if block_start is None:
                block_start = offset
            block_lines.append(raw_line)
            in_fence = (fence.group(1)[0], len(fence.group(1)))
            offset += len(raw_line)
            continue

        heading = _ATX_HEADING.match(line)
        if heading:
            flush_block()
            level = len(heading.group(1))
            title = re.sub(r"[ \t]+#+[ \t]*$", "", heading.group(2)).strip()
            if title:
                while headings and headings[-1][0] >= level:
                    headings.pop()
                headings.append((level, title))
                sections.append(_Section(headings=tuple(headings), blocks=[]))
            offset += len(raw_line)
            continue

        if not line.strip():
            flush_block()
        else:
            if block_start is None:
                block_start = offset
            block_lines.append(raw_line)
        offset += len(raw_line)

    flush_block()
    return [section for section in sections if section.blocks]


def _heading_prefix(headings: tuple[tuple[int, str], ...]) -> str:
    return "\n".join(f"{'#' * level} {title}" for level, title in headings)


def _make_chunk(
    *,
    chunk_index: int,
    body: str,
    heading_prefix: str,
    heading_path: tuple[str, ...],
    char_start: int,
    char_end: int,
) -> MarkdownChunk:
    text = f"{heading_prefix}\n\n{body}" if heading_prefix else body
    return MarkdownChunk(
        chunk_index=chunk_index,
        text=text,
        section_heading=heading_path[-1] if heading_path else None,
        heading_path=heading_path,
        char_start=char_start,
        char_end=char_end,
    )


def _split_long_text(
    text: str,
    *,
    max_chars: int,
    overlap_chars: int,
) -> list[tuple[str, int, int]]:
    pieces: list[tuple[str, int, int]] = []
    cursor = 0
    while cursor < len(text):
        limit = min(cursor + max_chars, len(text))
        end = limit
        if limit < len(text):
            boundary = max(
                text.rfind(" ", cursor + 1, limit + 1),
                text.rfind("\n", cursor + 1, limit + 1),
            )
            if boundary > cursor + max_chars // 3:
                end = boundary

        piece = text[cursor:end].strip()
        if not piece:
            cursor = end + 1
            continue
        leading = len(text[cursor:end]) - len(text[cursor:end].lstrip())
        piece_start = cursor + leading
        piece_end = piece_start + len(piece)
        pieces.append((piece, piece_start, piece_end))
        if end >= len(text):
            break

        if overlap_chars == 0:
            next_cursor = end
        else:
            next_cursor = max(cursor + 1, end - overlap_chars)
            while next_cursor > cursor and not text[next_cursor].isspace():
                next_cursor -= 1
            while next_cursor < end and text[next_cursor].isspace():
                next_cursor += 1
        cursor = next_cursor

    return pieces
