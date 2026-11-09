import pytest
from pydantic import ValidationError

from northwind_backoffice.config import Settings

DB_URL = "postgresql+psycopg://user:s3cret-db-pass@127.0.0.1:5432/northwind_backoffice"
AGENT = "agent-token-not-real-0123456789abcdef"
ADMIN = "admin-token-not-real-0123456789abcdef"


def test_reads_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BACKOFFICE_DATABASE_URL", DB_URL)
    monkeypatch.setenv("BACKOFFICE_AGENT_TOKEN", AGENT)
    monkeypatch.setenv("BACKOFFICE_ADMIN_TOKEN", ADMIN)
    # The API's unprefixed variable must not be picked up by the backoffice.
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://other@127.0.0.1/api")
    settings = Settings(_env_file=None)
    assert settings.database_url.get_secret_value() == DB_URL
    assert settings.agent_token.get_secret_value() == AGENT


def test_secrets_are_hidden_in_repr() -> None:
    settings = Settings(database_url=DB_URL, agent_token=AGENT, admin_token=ADMIN)
    text = repr(settings) + str(settings.model_dump())
    for secret in ("s3cret-db-pass", AGENT, ADMIN):
        assert secret not in text


def test_rejects_url_without_psycopg_driver() -> None:
    bad = "postgresql://user:s3cret-db-pass@127.0.0.1:5432/app"
    with pytest.raises(ValidationError) as excinfo:
        Settings(database_url=bad, agent_token=AGENT, admin_token=ADMIN)
    assert "s3cret-db-pass" not in str(excinfo.value)


@pytest.mark.parametrize("field", ["agent_token", "admin_token"])
def test_rejects_short_token(field: str) -> None:
    values = {"database_url": DB_URL, "agent_token": AGENT, "admin_token": ADMIN}
    values[field] = "too-short-placeholder"
    with pytest.raises(ValidationError, match="at least 32 characters") as excinfo:
        Settings.model_validate(values)
    assert "too-short-placeholder" not in str(excinfo.value)


def test_rejects_equal_tokens() -> None:
    with pytest.raises(ValidationError, match="must differ") as excinfo:
        Settings(database_url=DB_URL, agent_token=AGENT, admin_token=AGENT)
    assert AGENT not in str(excinfo.value)
