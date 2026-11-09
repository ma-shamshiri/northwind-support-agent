"""Splitting documents into retrievable chunks.

Documents are split on Markdown section boundaries, so a procedure stays whole:

1. Text between the title and the first `## ` section becomes an "Introduction"
   chunk, if there is any.
2. Each `## ` section is one chunk if it fits in `max_chars`.
3. A larger section is split at its `### ` subsections; a part that still does not
   fit is split at blank-line boundaries (paragraphs, whole lists and tables),
   and only a single block that is itself too large is cut by lines.

Sizes are counted in characters (2,000 characters is roughly 400-500 tokens of
English); token counts come from the provider's usage report, so no tokenizer is
needed here.

A chunk keeps its original text (including its own heading line) for display and
citations. What is embedded can carry a short contextual header naming the document
and the section path, so a chunk like "3. Release the button" still says which
device and which procedure it belongs to. Whether the header is used is part of the
profile, so the two can be compared in evaluation.
"""

import hashlib
import re
from dataclasses import dataclass

from northwind_knowledge.documents import Document, slugify

INTRODUCTION = "Introduction"

_HEADING = re.compile(r"^(#{1,3})\s+(.+?)\s*#*\s*$")
_FENCE = re.compile(r"^(```|~~~)")


@dataclass(frozen=True)
class ChunkingProfile:
    name: str
    max_chars: int
    context_header: bool


PROFILES = {
    profile.name: profile
    for profile in (
        ChunkingProfile("sections-2000-ctx", max_chars=2000, context_header=True),
        ChunkingProfile("sections-2000-plain", max_chars=2000, context_header=False),
    )
}
DEFAULT_PROFILE = PROFILES["sections-2000-ctx"]


@dataclass(frozen=True)
class Chunk:
    ordinal: int
    # The chunk's own heading, for example "E-104: gateway not activated".
    section: str
    # Title and headings down to the chunk, joined with " > ".
    section_path: str
    # Slugs of the sections the chunk belongs to or contains, for evaluation labels.
    section_slugs: tuple[str, ...]
    text: str
    embed_input: str

    @property
    def input_hash(self) -> bytes:
        return hashlib.sha256(self.embed_input.encode("utf-8")).digest()


@dataclass
class _Section:
    heading: str
    level: int
    lines: list[str]


def chunk_document(document: Document, profile: ChunkingProfile) -> list[Chunk]:
    """The chunks of `document` under `profile`, in document order."""
    pieces: list[tuple[list[str], str, tuple[str, ...]]] = []
    intro, sections = _split(document.body)
    if intro.strip():
        pieces.append(([INTRODUCTION], intro.strip(), (slugify(INTRODUCTION),)))
    for h2, subsections in sections:
        whole = _render(h2, subsections)
        slugs = (slugify(h2.heading), *(slugify(s.heading) for s in subsections))
        if len(whole) <= profile.max_chars:
            pieces.append(([h2.heading], whole, slugs))
            continue
        lead = _render(h2, [])
        # A lead that is only the heading line adds nothing: the path carries it.
        if lead.count("\n") > 0:
            for part in _fit(lead, profile.max_chars):
                pieces.append(([h2.heading], part, (slugify(h2.heading),)))
        for sub in subsections:
            path = [h2.heading, sub.heading]
            sub_slugs = (slugify(h2.heading), slugify(sub.heading))
            for part in _fit(_render(sub, []), profile.max_chars):
                pieces.append((path, part, sub_slugs))

    chunks: list[Chunk] = []
    for ordinal, (path, text, slugs) in enumerate(pieces):
        section_path = " > ".join([document.title, *path])
        embed_input = (
            f"Document: {document.title}\nSection: {' > '.join(path)}\n\n{text}"
            if profile.context_header
            else text
        )
        chunks.append(Chunk(ordinal, path[-1], section_path, slugs, text, embed_input))
    return chunks


def _split(body: str) -> tuple[str, list[tuple[_Section, list[_Section]]]]:
    """Introduction text, and each `##` section with its `###` subsections."""
    intro: list[str] = []
    sections: list[tuple[_Section, list[_Section]]] = []
    current: _Section | None = None
    in_fence = False
    for line in body.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
        match = None if in_fence else _HEADING.match(line)
        if match and len(match.group(1)) == 1:
            continue  # the title; it is carried by the section path
        if match and len(match.group(1)) == 2:
            current = _Section(match.group(2), 2, [])
            sections.append((current, []))
        elif match and sections:
            current = _Section(match.group(2), 3, [])
            sections[-1][1].append(current)
        elif current is None:
            intro.append(line)
        else:
            current.lines.append(line)
    return "\n".join(intro), sections


def _render(section: _Section, subsections: list[_Section]) -> str:
    parts = [f"{'#' * section.level} {section.heading}\n\n" + "\n".join(section.lines).strip()]
    parts += [_render(sub, []) for sub in subsections]
    return "\n\n".join(part.strip() for part in parts).strip()


def _fit(text: str, max_chars: int) -> list[str]:
    """Packs blank-line-separated blocks greedily into parts of at most `max_chars`."""
    if len(text) <= max_chars:
        return [text]
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
    units = [unit for block in blocks for unit in _cut(block, max_chars)]
    parts: list[str] = []
    current = ""
    for unit in units:
        candidate = f"{current}\n\n{unit}" if current else unit
        if len(candidate) <= max_chars:
            current = candidate
        else:
            parts.append(current)
            current = unit
    if current:
        parts.append(current)
    return parts


def _cut(block: str, max_chars: int) -> list[str]:
    """Cuts a single oversized block by lines, and an oversized line by characters."""
    if len(block) <= max_chars:
        return [block]
    pieces: list[str] = []
    current = ""
    for line in block.splitlines():
        while len(line) > max_chars:
            pieces.append(line[:max_chars])
            line = line[max_chars:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) <= max_chars:
            current = candidate
        else:
            pieces.append(current)
            current = line
    if current:
        pieces.append(current)
    return pieces
