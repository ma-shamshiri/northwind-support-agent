import uuid

from northwind_knowledge.cli import _by_method
from northwind_knowledge.retrieval import Method, RetrievedChunk


def _chunk(document_id: str, section: str, score: float) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=document_id,
        title="Title",
        section=section,
        section_path=f"Title > {section}",
        section_slugs=("slug",),
        text="text",
        score=score,
    )


def test_each_method_is_its_own_block_with_sections_intact() -> None:
    results = {
        Method.KEYWORD: [_chunk("nw-ont2-lights", "The four lights", 0.5)],
        Method.VECTOR: [_chunk("nw-ont2-lights", "When all lights look normal", 0.8)],
        Method.HYBRID: [
            _chunk("nw-ont2-lights", "The four lights", 0.03),
            _chunk("nw-ont2-lights", "When all lights look normal", 0.02),
        ],
    }
    out = _by_method(results)
    lines = out.splitlines()
    assert [line for line in lines if line in {m.value for m in Method}] == [
        "keyword",
        "vector",
        "hybrid",
    ]
    hybrid = lines[lines.index("hybrid") :]
    assert "   1. nw-ont2-lights" in hybrid
    assert "      The four lights  (score 0.0300)" in hybrid
    assert "      When all lights look normal  (score 0.0200)" in hybrid


def test_lines_fit_a_narrow_terminal_even_with_long_names() -> None:
    long_section = "A very long section heading that keeps going " * 4
    long_document = "a-document-id-that-is-much-longer-than-usual-" * 3
    results = {method: [_chunk(long_document, long_section, 0.1234)] for method in Method}
    out = _by_method(results)
    assert max(len(line) for line in out.splitlines()) <= 80
    assert "...  (score 0.1234)" in out


def test_a_method_without_results_says_so() -> None:
    results: dict[Method, list[RetrievedChunk]] = {method: [] for method in Method}
    assert _by_method(results).splitlines().count("      (no results)") == 3
