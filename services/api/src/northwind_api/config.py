"""Application settings, read from environment variables and `.env`."""

from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    """Only the database connection: enough for migrations and the operator CLI.

    Secret values are `SecretStr`, so they print as `**********` in reprs, logs and
    validation errors. Read them with `.get_secret_value()` only where they are used.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        # `.env` also holds variables for Compose and tests; ignore what we don't read.
        extra="ignore",
        # Keep raw input values (which may be connection strings with passwords)
        # out of validation error messages.
        hide_input_in_errors=True,
    )

    database_url: SecretStr

    @field_validator("database_url")
    @classmethod
    def _require_psycopg_driver(cls, value: SecretStr) -> SecretStr:
        # Without the explicit driver SQLAlchemy would pick psycopg2, which is not
        # installed; failing here gives a clearer message than a later import error.
        if not value.get_secret_value().startswith("postgresql+psycopg://"):
            raise ValueError("must start with postgresql+psycopg://")
        return value


class Settings(DatabaseSettings):
    """Settings for the API process, validated once at startup; invalid configuration
    stops the app from starting."""

    redis_url: SecretStr
    readiness_timeout_seconds: float = Field(default=1.0, gt=0, le=10)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @field_validator("redis_url")
    @classmethod
    def _require_redis_scheme(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith(("redis://", "rediss://")):
            raise ValueError("must start with redis:// or rediss://")
        return value
