"""Loading and structural validation of knowledge base documents.

A document is a Markdown file in `knowledge_base/` with YAML front matter between
two `---` lines. The file stem is the document id. Everything is validated up front
and all problems are reported together, so one run shows every broken file.

Consistency with the backoffice (prices, limits, models) is checked separately, in
`facts.py`.
"""

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml

CATEGORIES = frozenset(
    {
        "equipment",
        "troubleshooting",
        "plans",
        "billing",
        "credits",
        "outages",
        "appointments",
        "moving",
        "faq",
    }
)

_REQUIRED_KEYS = frozenset({"id", "title", "category", "status", "last_reviewed"})
_OPTIONAL_KEYS = frozenset({"applies_to", "superseded_by", "facts", "other_amounts"})
_ID = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE = re.compile(r"^(```|~~~)")


class Status(StrEnum):
    CURRENT = "current"
    # Kept for history and ingested, but excluded from retrieval by default.
    SUPERSEDED = "superseded"


@dataclass(frozen=True)
class Heading:
    level: int
    text: str
    slug: str


@dataclass(frozen=True)
class Document:
    id: str
    title: str
    category: str
    status: Status
    last_reviewed: date
    applies_to: tuple[str, ...]
    superseded_by: str | None
    # Names of the system facts this document states; see facts.py.
    facts: tuple[str, ...]
    # Dollar amounts the document may mention that are not system facts, for
    # example a worked example of a prorated charge.
    other_amounts: tuple[str, ...]
    body: str
    # Lines before the body (the front matter), so problems can name file lines.
    body_offset: int
    path: Path
    # SHA-256 of the whole file (front matter and body), as read.
    source_hash: bytes


class KnowledgeBaseError(Exception):
    """One or more documents are invalid. `problems` lists every one found."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__(f"{len(problems)} problem(s) in the knowledge base")
        self.problems = problems


def slugify(text: str) -> str:
    """Heading slug used in evaluation labels: lowercase words joined by hyphens."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def headings(body: str) -> list[Heading]:
    """ATX headings outside fenced code blocks, in document order."""
    found: list[Heading] = []
    in_fence = False
    for line in body.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = _HEADING.match(line)
        if match:
            text = match.group(2)
            found.append(Heading(len(match.group(1)), text, slugify(text)))
    return found


def load_documents(directory: Path) -> list[Document]:
    """Loads and validates every `*.md` file except README.md, sorted by id.

    Raises KnowledgeBaseError listing every problem found.
    """
    problems: list[str] = []
    documents: list[Document] = []
    paths = sorted(p for p in directory.glob("*.md") if p.name != "README.md")
    if not paths:
        raise KnowledgeBaseError([f"{directory}: no documents found"])
    for path in paths:
        document, errors = parse_document(path)
        problems.extend(f"{path.name}: {error}" for error in errors)
        if document is not None:
            documents.append(document)
    problems.extend(_cross_document_problems(documents))
    if problems:
        raise KnowledgeBaseError(problems)
    return sorted(documents, key=lambda d: d.id)


def parse_document(path: Path) -> tuple[Document | None, list[str]]:
    """Parses one file. Returns the document (None if unusable) and its problems."""
    text = path.read_text(encoding="utf-8")
    match = _FRONT_MATTER.match(text)
    if match is None:
        return None, ["missing YAML front matter between '---' lines at the top"]
    try:
        meta = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        return None, [f"front matter is not valid YAML: {exc}"]
    if not isinstance(meta, dict):
        return None, ["front matter must be a mapping"]

    errors: list[str] = []
    keys = set(meta)
    if missing := _REQUIRED_KEYS - keys:
        errors.append(f"missing front matter keys: {', '.join(sorted(missing))}")
    if unknown := keys - _REQUIRED_KEYS - _OPTIONAL_KEYS:
        errors.append(f"unknown front matter keys: {', '.join(sorted(unknown))}")
    if errors:
        return None, errors

    body = text[match.end() :]
    doc_id = meta["id"]
    title = meta["title"]
    category = meta["category"]
    reviewed = meta["last_reviewed"]
    superseded_by = meta.get("superseded_by")

    if not isinstance(doc_id, str) or not _ID.match(doc_id):
        errors.append("id must be lowercase words joined by hyphens")
    elif doc_id != path.stem:
        errors.append(f"id {doc_id!r} must equal the file name {path.stem!r}")
    if not isinstance(title, str) or not title.strip():
        errors.append("title must be a non-empty string")
    if category not in CATEGORIES:
        errors.append(f"category must be one of: {', '.join(sorted(CATEGORIES))}")
    try:
        status = Status(meta["status"])
    except ValueError:
        errors.append("status must be 'current' or 'superseded'")
        status = Status.CURRENT
    if not isinstance(reviewed, date):
        errors.append("last_reviewed must be a date (YYYY-MM-DD)")
    if status is Status.SUPERSEDED and not isinstance(superseded_by, str):
        errors.append("a superseded document needs superseded_by")
    if status is Status.CURRENT and superseded_by is not None:
        errors.append("a current document cannot have superseded_by")
    applies_to = _string_list(meta.get("applies_to"), "applies_to", errors)
    facts = _string_list(meta.get("facts"), "facts", errors)
    other_amounts = _string_list(meta.get("other_amounts"), "other_amounts", errors)
    errors.extend(_body_problems(body, title if isinstance(title, str) else ""))
    if errors:
        return None, errors

    return (
        Document(
            id=doc_id,
            title=title,
            category=category,
            status=status,
            last_reviewed=reviewed,
            applies_to=applies_to,
            superseded_by=superseded_by,
            facts=facts,
            other_amounts=other_amounts,
            body=body,
            body_offset=text[: match.end()].count("\n"),
            path=path,
            source_hash=hashlib.sha256(text.encode("utf-8")).digest(),
        ),
        [],
    )


def _string_list(value: Any, key: str, errors: list[str]) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        errors.append(f"{key} must be a list of strings")
        return ()
    return tuple(value)


def _body_problems(body: str, title: str) -> list[str]:
    errors: list[str] = []
    found = headings(body)
    top = [h for h in found if h.level == 1]
    if len(top) != 1 or found[0].level != 1:
        errors.append("the body must start with exactly one '# ' heading")
    elif top[0].text != title:
        errors.append(f"the '# ' heading must equal the title {title!r}")
    if not any(h.level == 2 for h in found):
        errors.append("the body needs at least one '## ' section")
    if any(h.level > 3 for h in found):
        errors.append("headings deeper than '###' are not used")
    # Evaluation labels name sections by slug, so a slug must identify one section.
    slugs = [h.slug for h in found if h.level > 1]
    if duplicates := sorted({s for s in slugs if slugs.count(s) > 1}):
        errors.append(f"duplicate section headings: {', '.join(duplicates)}")
    # Chunking names the text before the first section "Introduction".
    if "introduction" in slugs:
        errors.append("'Introduction' is reserved for the text before the first section")
    return errors


def _cross_document_problems(documents: Iterable[Document]) -> list[str]:
    by_id = {d.id: d for d in documents}
    errors: list[str] = []
    for document in by_id.values():
        target = document.superseded_by
        if target is None:
            continue
        if target not in by_id:
            errors.append(f"{document.path.name}: superseded_by {target!r} does not exist")
        elif by_id[target].status is not Status.CURRENT:
            errors.append(f"{document.path.name}: superseded_by {target!r} is not current")
    return errors
