from datetime import date
from pathlib import Path

from northwind_knowledge.chunking import (
    DEFAULT_PROFILE,
    PROFILES,
    ChunkingProfile,
    chunk_document,
)
from northwind_knowledge.documents import Document, Status, load_documents

KNOWLEDGE_BASE = Path(__file__).resolve().parents[4] / "knowledge_base"


def _doc(body: str, title: str = "Gateway guide") -> Document:
    return Document(
        id="doc",
        title=title,
        category="equipment",
        status=Status.CURRENT,
        last_reviewed=date(2026, 10, 1),
        applies_to=(),
        superseded_by=None,
        facts=(),
        other_amounts=(),
        body=body,
        body_offset=0,
        path=Path("doc.md"),
        source_hash=b"",
    )


BODY = """
# Gateway guide

Which model this covers.

## Restart

1. Unplug it.
2. Wait 30 seconds.

## Factory reset

Only when a restart fails.

### Steps

Hold the button for 10 seconds.

### Afterwards

Set the Wi-Fi name again.
"""


def test_splits_on_sections_and_keeps_subsections_together() -> None:
    chunks = chunk_document(_doc(BODY), DEFAULT_PROFILE)
    assert [(c.ordinal, c.section, c.section_slugs) for c in chunks] == [
        (0, "Introduction", ("introduction",)),
        (1, "Restart", ("restart",)),
        (2, "Factory reset", ("factory-reset", "steps", "afterwards")),
    ]
    assert chunks[1].text == "## Restart\n\n1. Unplug it.\n2. Wait 30 seconds."
    assert chunks[1].section_path == "Gateway guide > Restart"
    assert "### Steps\n\nHold the button" in chunks[2].text


def test_context_header_is_embedded_but_not_part_of_the_text() -> None:
    with_header = chunk_document(_doc(BODY), PROFILES["sections-2000-ctx"])[1]
    without = chunk_document(_doc(BODY), PROFILES["sections-2000-plain"])[1]
    assert with_header.embed_input == (
        "Document: Gateway guide\nSection: Restart\n\n" + with_header.text
    )
    assert without.embed_input == without.text == with_header.text
    assert with_header.input_hash != without.input_hash


def test_oversized_section_splits_at_subsections() -> None:
    small = ChunkingProfile("test", max_chars=70, context_header=True)
    chunks = chunk_document(_doc(BODY), small)
    reset = [c for c in chunks if c.section_path.startswith("Gateway guide > Factory reset")]
    assert [(c.section, c.section_path, c.section_slugs) for c in reset] == [
        ("Factory reset", "Gateway guide > Factory reset", ("factory-reset",)),
        ("Steps", "Gateway guide > Factory reset > Steps", ("factory-reset", "steps")),
        (
            "Afterwards",
            "Gateway guide > Factory reset > Afterwards",
            ("factory-reset", "afterwards"),
        ),
    ]
    assert "Section: Factory reset > Steps" in reset[1].embed_input


def test_a_heading_only_lead_is_dropped_when_splitting() -> None:
    body = "# T\n\n## Big\n\n### One\n\n" + "a " * 30 + "\n\n### Two\n\n" + "b " * 30 + "\n"
    chunks = chunk_document(_doc(body, title="T"), ChunkingProfile("t", 80, False))
    assert [c.section for c in chunks] == ["One", "Two"]


def test_oversized_subsection_splits_at_paragraphs_then_lines() -> None:
    paragraphs = "\n\n".join(f"Paragraph {i} " + "word " * 10 for i in range(4))
    body = f"# T\n\n## Long\n\n{paragraphs}\n"
    profile = ChunkingProfile("t", max_chars=130, context_header=False)
    chunks = chunk_document(_doc(body, title="T"), profile)
    assert len(chunks) > 1
    assert all(len(c.text) <= 130 for c in chunks)
    assert all(c.section == "Long" for c in chunks)
    # Nothing is lost or reordered.
    joined = " ".join(c.text for c in chunks).split()
    assert joined == f"## Long {paragraphs}".split()

    one_block = "# T\n\n## Table\n\n" + "\n".join(f"| row {i} | value |" for i in range(20)) + "\n"
    rows = chunk_document(_doc(one_block, title="T"), profile)
    assert len(rows) > 1
    assert all(len(c.text) <= 130 for c in rows)


def test_headings_inside_code_fences_are_text() -> None:
    body = "# T\n\n## Real\n\n```\n## not a section\n```\n"
    chunks = chunk_document(_doc(body, title="T"), DEFAULT_PROFILE)
    assert [c.section for c in chunks] == ["Real"]
    assert "## not a section" in chunks[0].text


def test_chunking_is_deterministic() -> None:
    first = chunk_document(_doc(BODY), DEFAULT_PROFILE)
    second = chunk_document(_doc(BODY), DEFAULT_PROFILE)
    assert [c.input_hash for c in first] == [c.input_hash for c in second]


def test_real_corpus_chunks_fit_the_profile() -> None:
    for document in load_documents(KNOWLEDGE_BASE):
        chunks = chunk_document(document, DEFAULT_PROFILE)
        assert chunks, document.id
        assert all(0 < len(c.text) <= DEFAULT_PROFILE.max_chars for c in chunks), document.id
        assert [c.ordinal for c in chunks] == list(range(len(chunks)))
