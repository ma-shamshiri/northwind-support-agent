import pytest
from pydantic import ValidationError

from northwind_api.config import Settings

DB_URL = "postgresql+psycopg://user:s3cret-db-pass@127.0.0.1:5432/app"
REDIS_URL = "redis://127.0.0.1:6379/0"


def test_secrets_are_hidden_in_repr() -> None:
    settings = Settings(database_url=DB_URL, redis_url=REDIS_URL)
    assert "s3cret-db-pass" not in repr(settings)
    assert "s3cret-db-pass" not in str(settings.model_dump())
    assert settings.database_url.get_secret_value() == DB_URL


def test_rejects_url_without_psycopg_driver() -> None:
    bad = "postgresql://user:s3cret-db-pass@127.0.0.1:5432/app"
    with pytest.raises(ValidationError) as excinfo:
        Settings(database_url=bad, redis_url=REDIS_URL)
    # The rejected value contains a password and must not appear in the error.
    assert "s3cret-db-pass" not in str(excinfo.value)
    assert "postgresql+psycopg://" in str(excinfo.value)


def test_rejects_non_redis_url() -> None:
    with pytest.raises(ValidationError):
        Settings(database_url=DB_URL, redis_url="http://127.0.0.1:6379")


@pytest.mark.parametrize("timeout", [0, -1, 11])
def test_rejects_out_of_range_readiness_timeout(timeout: float) -> None:
    with pytest.raises(ValidationError):
        Settings(
            database_url=DB_URL,
            redis_url=REDIS_URL,
            readiness_timeout_seconds=timeout,
        )
