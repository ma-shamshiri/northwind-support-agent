from pathlib import Path

import pytest
from sqlalchemy.engine import URL

from northwind_knowledge.cli import main

pytestmark = pytest.mark.integration

KNOWLEDGE_BASE = Path(__file__).resolve().parents[4] / "knowledge_base"


@pytest.fixture
def database(sync_url: URL, monkeypatch: pytest.MonkeyPatch) -> None:
    # The commands read DATABASE_URL; point it at the emptied test database.
    monkeypatch.setenv("DATABASE_URL", sync_url.render_as_string(hide_password=False))


def _ingest(*extra: str) -> int:
    return main(["ingest", "--knowledge-base", str(KNOWLEDGE_BASE), *extra])


@pytest.mark.usefixtures("database")
def test_ingest_with_the_fake_provider_then_again(capsys: pytest.CaptureFixture[str]) -> None:
    assert _ingest("--provider", "fake") == 0
    first = capsys.readouterr().out
    assert "Ingestion: profile sections-2000-ctx, model fake-hash, 64 dimensions" in first
    assert "inputs embedded: 0;" not in first

    assert _ingest("--provider", "fake") == 0
    second = capsys.readouterr().out
    assert "embedding calls: 0; inputs embedded: 0; tokens reported: 0" in second


@pytest.mark.usefixtures("database")
def test_dry_run_for_openai_needs_no_key(capsys: pytest.CaptureFixture[str]) -> None:
    assert _ingest("--dry-run") == 0
    out = capsys.readouterr().out
    assert "Dry run (nothing written, nothing called)" in out
    # Without --model, the retrieval default; --model alone means the full size.
    assert "model text-embedding-3-large, 1536 dimensions" in out
    assert _ingest("--dry-run", "--model", "text-embedding-3-large") == 0
    assert "model text-embedding-3-large, 3072 dimensions" in capsys.readouterr().out
    assert _ingest("--dry-run", "--model", "text-embedding-3-small") == 0
    assert "model text-embedding-3-small, 1536 dimensions" in capsys.readouterr().out


@pytest.mark.usefixtures("database")
def test_real_openai_run_without_a_key_stops(capsys: pytest.CaptureFixture[str]) -> None:
    # The fixture blanks OPENAI_API_KEY, so this never reaches the network.
    assert _ingest() == 2
    assert "OPENAI_API_KEY is not set" in capsys.readouterr().err


@pytest.mark.usefixtures("database")
def test_search_prints_all_three_methods(capsys: pytest.CaptureFixture[str]) -> None:
    assert _ingest("--provider", "fake") == 0
    capsys.readouterr()
    assert main(["search", "--provider", "fake", "-k", "3", "NW-G5e reset"]) == 0
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert [line for line in lines if line in {"keyword", "vector", "hybrid"}] == [
        "keyword",
        "vector",
        "hybrid",
    ]
    assert "   1. nw-g5e-reset" in lines
    assert sum(line.startswith("   3. ") for line in lines) == 3
    assert max(len(line) for line in lines) <= 80
    assert "Query embedding tokens: 3" in out


@pytest.mark.usefixtures("database")
def test_search_with_openai_needs_a_key(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["search", "anything"]) == 2
    assert "OPENAI_API_KEY is not set" in capsys.readouterr().err
