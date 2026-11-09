from pathlib import Path

import pytest

from northwind_knowledge.documents import (
    KnowledgeBaseError,
    Status,
    headings,
    load_documents,
    parse_document,
    slugify,
)

VALID = """---
id: sample-doc
title: Sample document
category: troubleshooting
applies_to: [NW-G5]
status: current
last_reviewed: 2026-10-01
facts: [device.NW-G5]
---

# Sample document

Intro.

## First step

Text.

### Detail

More.
"""


def _write(directory: Path, name: str, text: str) -> Path:
    path = directory / f"{name}.md"
    path.write_text(text, encoding="utf-8")
    return path


def _errors(tmp_path: Path, text: str, name: str = "sample-doc") -> list[str]:
    document, errors = parse_document(_write(tmp_path, name, text))
    assert document is None
    return errors


def test_parses_a_valid_document(tmp_path: Path) -> None:
    document, errors = parse_document(_write(tmp_path, "sample-doc", VALID))
    assert errors == []
    assert document is not None
    assert (document.id, document.title, document.status) == (
        "sample-doc",
        "Sample document",
        Status.CURRENT,
    )
    assert document.applies_to == ("NW-G5",)
    assert document.facts == ("device.NW-G5",)
    assert document.body.startswith("\n# Sample document")
    # Nine front matter lines (two markers, seven keys), so body line 1 is file line 10.
    assert document.body_offset == 9
    assert len(document.source_hash) == 32


def test_source_hash_changes_with_content(tmp_path: Path) -> None:
    first, _ = parse_document(_write(tmp_path, "sample-doc", VALID))
    second, _ = parse_document(_write(tmp_path, "sample-doc", VALID + "\nAdded.\n"))
    assert first is not None
    assert second is not None
    assert first.source_hash != second.source_hash


def test_rejects_missing_front_matter(tmp_path: Path) -> None:
    assert _errors(tmp_path, "# Sample document\n\n## A\n") == [
        "missing YAML front matter between '---' lines at the top"
    ]


def test_rejects_id_that_differs_from_file_name(tmp_path: Path) -> None:
    errors = _errors(tmp_path, VALID, name="other-name")
    assert errors == ["id 'sample-doc' must equal the file name 'other-name'"]


def test_rejects_unknown_and_missing_keys(tmp_path: Path) -> None:
    text = VALID.replace("category: troubleshooting\n", "colour: blue\n")
    errors = _errors(tmp_path, text)
    assert "missing front matter keys: category" in errors
    assert "unknown front matter keys: colour" in errors


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (("category: troubleshooting", "category: recipes"), "category must be one of"),
        (("status: current", "status: draft"), "status must be 'current' or 'superseded'"),
        (("last_reviewed: 2026-10-01", "last_reviewed: soon"), "last_reviewed must be a date"),
        (("applies_to: [NW-G5]", "applies_to: NW-G5"), "applies_to must be a list of strings"),
        (("status: current", "status: superseded"), "a superseded document needs superseded_by"),
        (
            ("status: current", "status: current\nsuperseded_by: other"),
            "a current document cannot have superseded_by",
        ),
        (("# Sample document", "# Another title"), "the '# ' heading must equal the title"),
        (("### Detail", "## First step"), "duplicate section headings: first-step"),
        (("### Detail", "#### Detail"), "headings deeper than '###' are not used"),
        (("## First step", "## Introduction"), "'Introduction' is reserved"),
    ],
)
def test_rejects_invalid_fields(tmp_path: Path, change: tuple[str, str], expected: str) -> None:
    errors = _errors(tmp_path, VALID.replace(*change))
    assert any(error.startswith(expected) for error in errors), errors


def test_requires_a_level_two_section(tmp_path: Path) -> None:
    text = VALID.split("## First step")[0]
    assert "the body needs at least one '## ' section" in _errors(tmp_path, text)


def test_headings_ignore_fenced_code() -> None:
    body = "# Title\n\n```\n## not a heading\n```\n\n## Real one\n"
    assert [(h.level, h.slug) for h in headings(body)] == [(1, "title"), (2, "real-one")]


def test_slugify() -> None:
    assert slugify("E-104: gateway not activated") == "e-104-gateway-not-activated"
    assert slugify("  2.4 GHz and 5 GHz Wi-Fi ") == "2-4-ghz-and-5-ghz-wi-fi"


def test_load_reports_every_problem_and_checks_superseded_targets(tmp_path: Path) -> None:
    _write(tmp_path, "sample-doc", VALID)
    old = VALID.replace("id: sample-doc", "id: old-doc").replace(
        "status: current", "status: superseded\nsuperseded_by: missing-doc"
    )
    _write(tmp_path, "old-doc", old)
    _write(tmp_path, "broken", "no front matter")
    (tmp_path / "README.md").write_text("not a document")
    with pytest.raises(KnowledgeBaseError) as caught:
        load_documents(tmp_path)
    assert caught.value.problems == [
        "broken.md: missing YAML front matter between '---' lines at the top",
        "old-doc.md: superseded_by 'missing-doc' does not exist",
    ]


def test_load_returns_documents_sorted_by_id(tmp_path: Path) -> None:
    # By id, not file name: "sample-doc-2.md" sorts before "sample-doc.md".
    _write(tmp_path, "sample-doc", VALID)
    _write(tmp_path, "sample-doc-2", VALID.replace("id: sample-doc", "id: sample-doc-2"))
    assert [d.id for d in load_documents(tmp_path)] == ["sample-doc", "sample-doc-2"]


def test_load_rejects_empty_directory(tmp_path: Path) -> None:
    with pytest.raises(KnowledgeBaseError):
        load_documents(tmp_path)
