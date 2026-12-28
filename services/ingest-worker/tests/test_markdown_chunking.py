from pathlib import Path

import pytest

from rag_ingest import MarkdownChunk, chunk_markdown, chunk_markdown_file


def test_markdown_chunks_keep_heading_breadcrumbs_and_reset_overlap() -> None:
    markdown = """# Handbook

Introductory content.

## Authentication

""" + " ".join(f"authentication-word-{index}" for index in range(40)) + """

## Deployment

Deployment content is intentionally separate.
"""

    chunks = chunk_markdown(markdown, max_chars=150, overlap_chars=24)

    authentication = [chunk for chunk in chunks if chunk.section_heading == "Authentication"]
    deployment = [chunk for chunk in chunks if chunk.section_heading == "Deployment"]

    assert len(authentication) > 1
    assert all(chunk.heading_path == ("Handbook", "Authentication") for chunk in authentication)
    assert all(
        chunk.text.startswith("# Handbook\n## Authentication\n\n")
        for chunk in authentication
    )
    assert len(deployment) == 1
    assert "Authentication" not in deployment[0].text

    heading_words = {"#", "##", "Handbook", "Authentication"}
    previous_words = set(authentication[0].text.split()) - heading_words
    next_words = set(authentication[1].text.split()) - heading_words
    assert previous_words & next_words


def test_markdown_chunking_does_not_split_fenced_headings() -> None:
    markdown = """# Example

```markdown
# Not a real heading
inside the fence
```

## Real heading

Body.
"""

    chunks = chunk_markdown(markdown, max_chars=200, overlap_chars=20)

    assert [chunk.section_heading for chunk in chunks] == ["Example", "Real heading"]
    assert "# Not a real heading" in chunks[0].text
    assert chunks[0].heading_path == ("Example",)


def test_zero_overlap_does_not_duplicate_words() -> None:
    markdown = "# Notes\n\n" + " ".join(f"word-{index}" for index in range(30))

    chunks = chunk_markdown(markdown, max_chars=70, overlap_chars=0)

    assert len(chunks) > 1
    first_words = set(chunks[0].text.split()) - {"#", "Notes"}
    second_words = set(chunks[1].text.split()) - {"#", "Notes"}
    assert not first_words & second_words


def test_chunk_markdown_file_is_pure_file_io(tmp_path: Path) -> None:
    markdown_file = tmp_path / "policy.md"
    markdown_file.write_text("# Policy\n\nA short policy.", encoding="utf-8")

    chunks = chunk_markdown_file(markdown_file, max_chars=100, overlap_chars=10)

    assert chunks == (
        MarkdownChunk(
            chunk_index=0,
            text="# Policy\n\nA short policy.",
            section_heading="Policy",
            heading_path=("Policy",),
            char_start=10,
            char_end=25,
        ),
    )


@pytest.mark.parametrize(
    ("max_chars", "overlap_chars"),
    [(0, 0), (10, 10), (10, -1)],
)
def test_chunking_rejects_invalid_budgets(max_chars: int, overlap_chars: int) -> None:
    with pytest.raises(ValueError):
        chunk_markdown("# Heading\n\nBody", max_chars=max_chars, overlap_chars=overlap_chars)
