"""The operator CLI. Synchronous tests: the CLI runs its own event loop."""

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.engine import URL

from northwind_api.cli import main
from northwind_api.security import verify_password

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("clean_database")]

EMAIL = "Ops@Example.com"
PASSWORD = "cli-operator-password"


@pytest.fixture(autouse=True)
def _environment(monkeypatch: pytest.MonkeyPatch, test_database_url: URL) -> None:
    # Environment variables take precedence over `.env`.
    monkeypatch.setenv("DATABASE_URL", test_database_url.render_as_string(hide_password=False))
    monkeypatch.setenv("OPERATOR_EMAIL", EMAIL)
    monkeypatch.setenv("OPERATOR_PASSWORD", PASSWORD)


def test_creates_operator(db_engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["create-operator"]) == 0
    out, err = capsys.readouterr()
    assert out == "Created operator ops@example.com.\n"
    assert PASSWORD not in out + err
    with db_engine.connect() as conn:
        role, email, password_hash = conn.execute(
            text("SELECT role, email, password_hash FROM users")
        ).one()
    assert (role, email) == ("operator", "ops@example.com")
    assert verify_password(password_hash, PASSWORD)


def test_refuses_duplicate_operator(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["create-operator"]) == 0
    assert main(["create-operator"]) == 1
    assert "already exists" in capsys.readouterr().err


def test_refuses_short_password(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OPERATOR_PASSWORD", "short-pw")
    assert main(["create-operator"]) == 2
    out, err = capsys.readouterr()
    assert "at least 12 characters" in err
    assert "short-pw" not in out + err


def test_refuses_invalid_email(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OPERATOR_EMAIL", "not-an-email")
    assert main(["create-operator"]) == 2
    assert "must be an email address" in capsys.readouterr().err


def test_replaces_the_password_of_an_existing_operator_and_revokes_sessions(
    db_engine: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["create-operator"]) == 0
    with db_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO sessions (id, token_hash, user_id, expires_at)"
                " SELECT gen_random_uuid(), decode(repeat('ab', 32), 'hex'), id,"
                " now() + interval '1 hour' FROM users"
            )
        )
    monkeypatch.setenv("OPERATOR_PASSWORD", "a-new-operator-password")
    assert main(["create-operator", "--replace-password"]) == 0
    out, err = capsys.readouterr()
    assert out.endswith("Replaced the password of operator ops@example.com.\n")
    assert "a-new-operator-password" not in out + err
    with db_engine.connect() as conn:
        password_hash = conn.scalar(text("SELECT password_hash FROM users"))
        revoked = conn.scalar(text("SELECT revoked_at IS NOT NULL FROM sessions"))
    assert verify_password(password_hash, "a-new-operator-password")
    assert revoked


def test_replace_password_creates_a_missing_operator(db_engine: Engine) -> None:
    assert main(["create-operator", "--replace-password"]) == 0
    with db_engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM users WHERE role = 'operator'")) == 1
