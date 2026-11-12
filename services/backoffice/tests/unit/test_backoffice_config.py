import pytest
from pydantic import ValidationError

from northwind_backoffice.config import Settings

DB_URL = "postgresql+psycopg://user:s3cret-db-pass@127.0.0.1:5432/northwind_backoffice"
AGENT = "agent-token-not-real-0123456789abcdef"
ADMIN = "admin-token-not-real-0123456789abcdef"
PROVISIONER = "provisioner-token-not-real-0123456789"


def test_reads_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BACKOFFICE_DATABASE_URL", DB_URL)
    monkeypatch.setenv("BACKOFFICE_AGENT_TOKEN", AGENT)
    monkeypatch.setenv("BACKOFFICE_ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("BACKOFFICE_PROVISIONER_TOKEN", PROVISIONER)
    # The API's unprefixed variable must not be picked up by the backoffice.
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://other@127.0.0.1/api")
    settings = Settings(_env_file=None)
    assert settings.database_url.get_secret_value() == DB_URL
    assert settings.agent_token.get_secret_value() == AGENT
    assert settings.provisioner_token.get_secret_value() == PROVISIONER


def test_secrets_are_hidden_in_repr() -> None:
    settings = Settings(
        database_url=DB_URL, agent_token=AGENT, admin_token=ADMIN, provisioner_token=PROVISIONER
    )
    text = repr(settings) + str(settings.model_dump())
    for secret in ("s3cret-db-pass", AGENT, ADMIN, PROVISIONER):
        assert secret not in text


def test_rejects_url_without_psycopg_driver() -> None:
    bad = "postgresql://user:s3cret-db-pass@127.0.0.1:5432/app"
    with pytest.raises(ValidationError) as excinfo:
        Settings(
            database_url=bad, agent_token=AGENT, admin_token=ADMIN, provisioner_token=PROVISIONER
        )
    assert "s3cret-db-pass" not in str(excinfo.value)


@pytest.mark.parametrize("field", ["agent_token", "admin_token", "provisioner_token"])
def test_rejects_short_token(field: str) -> None:
    values = {
        "database_url": DB_URL,
        "agent_token": AGENT,
        "admin_token": ADMIN,
        "provisioner_token": PROVISIONER,
    }
    values[field] = "too-short-placeholder"
    with pytest.raises(ValidationError, match="at least 32 characters") as excinfo:
        Settings.model_validate(values)
    assert "too-short-placeholder" not in str(excinfo.value)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("agent_token", "admin_token"),
        ("agent_token", "provisioner_token"),
        ("admin_token", "provisioner_token"),
    ],
)
def test_rejects_any_two_equal_tokens(first: str, second: str) -> None:
    values = {
        "database_url": DB_URL,
        "agent_token": AGENT,
        "admin_token": ADMIN,
        "provisioner_token": PROVISIONER,
    }
    values[second] = values[first]
    with pytest.raises(ValidationError, match="must all differ") as excinfo:
        Settings.model_validate(values)
    assert values[first] not in str(excinfo.value)


def test_reads_the_unprefixed_otlp_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    # The standard OpenTelemetry name is shared by every service, so it has no prefix.
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:4318")
    monkeypatch.setenv("BACKOFFICE_LOG_FORMAT", "text")
    settings = Settings(
        _env_file=None,
        database_url=DB_URL,
        agent_token=AGENT,
        admin_token=ADMIN,
        provisioner_token=PROVISIONER,
    )
    assert settings.otel_exporter_otlp_endpoint == "http://127.0.0.1:4318"
    assert settings.log_format == "text"
