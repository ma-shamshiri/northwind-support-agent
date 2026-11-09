"""Application settings, read from environment variables and `.env`."""

import re
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_ORIGIN = re.compile(r"https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?")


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
    demo_session_ttl_seconds: int = Field(default=2 * 60 * 60, gt=0)
    operator_session_ttl_seconds: int = Field(default=8 * 60 * 60, gt=0)
    # Browser origins allowed to call the API (the frontend's URL). Set as a JSON
    # list, for example ["http://localhost:3000"]. Empty means no cross-origin access.
    cors_allowed_origins: list[str] = []
    # The backoffice service (ADR 0002). The API holds two of its three tokens: the
    # provisioner token to create a sandbox per demo session, and (from the agent
    # turn, M5) the agent token. Never the admin token. The variable names match the
    # backoffice's own, so one local `.env` value serves both services.
    backoffice_url: str
    backoffice_provisioner_token: SecretStr
    # Timeout for each phase (read, write, pool) of a backoffice request; connecting
    # gets at most 2 seconds. There are no automatic retries (M10 adds a policy).
    backoffice_timeout_seconds: float = Field(default=10.0, gt=0, le=60)

    @field_validator("cors_allowed_origins")
    @classmethod
    def _require_explicit_origins(cls, origins: list[str]) -> list[str]:
        # An origin is scheme://host[:port] with no path. A wildcard is never allowed:
        # every origin the API trusts must be named.
        for origin in origins:
            if not _ORIGIN.fullmatch(origin):
                raise ValueError(
                    f"{origin!r} is not an origin like https://app.example.com (no * or path)"
                )
        return origins

    @field_validator("backoffice_url")
    @classmethod
    def _require_http_url(cls, value: str) -> str:
        if not re.fullmatch(r"https?://[^\s/]+", value.rstrip("/")):
            raise ValueError("must be an http:// or https:// base URL without a path")
        return value.rstrip("/")

    @field_validator("redis_url")
    @classmethod
    def _require_redis_scheme(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith(("redis://", "rediss://")):
            raise ValueError("must start with redis:// or rediss://")
        return value
