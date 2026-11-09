"""The admin CLI. Synchronous tests: the CLI runs without an event loop."""

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from northwind_backoffice.cli import main

pytestmark = pytest.mark.integration


def _drop(url: URL) -> None:
    # Test modules cannot import conftest, so this repeats its drop helper.
    engine = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as conn:
            name = conn.dialect.identifier_preparer.quote(url.database or "")
            conn.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
    finally:
        engine.dispose()


def _exists(url: URL) -> bool:
    engine = create_engine(url.set(database="postgres"))
    try:
        with engine.connect() as conn:
            found = conn.scalar(
                text("SELECT count(*) FROM pg_database WHERE datname = :n"), {"n": url.database}
            )
    finally:
        engine.dispose()
    return bool(found == 1)


def test_create_database_creates_once_then_reports_existing(
    empty_database_url: URL,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _drop(empty_database_url)
    assert not _exists(empty_database_url)
    url = empty_database_url.render_as_string(hide_password=False)
    monkeypatch.setenv("BACKOFFICE_DATABASE_URL", url)

    assert main(["create-database"]) == 0
    assert _exists(empty_database_url)
    assert main(["create-database"]) == 0

    out, err = capsys.readouterr()
    name = empty_database_url.database
    assert out == f"Created database {name}.\nDatabase {name} already exists.\n"
    assert err == ""


def test_create_database_rejects_invalid_url(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("BACKOFFICE_DATABASE_URL", "postgresql://user:s3cret@127.0.0.1/x")
    assert main(["create-database"]) == 2
    assert "s3cret" not in capsys.readouterr().err


def test_create_database_reports_unreachable_server_without_details(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(
        "BACKOFFICE_DATABASE_URL", "postgresql+psycopg://user:s3cret@127.0.0.1:1/x_test"
    )
    assert main(["create-database"]) == 1
    err = capsys.readouterr().err
    assert err == "Could not create database x_test: OperationalError.\n"
