"""Backoffice settings, read from `BACKOFFICE_*` environment variables and `.env`.

Every variable carries the `BACKOFFICE_` prefix: both services read the same local
`.env`, and unprefixed names such as `DATABASE_URL` already belong to the API.

The validators repeat some of the API's (northwind_api.config) on purpose: the two
services share no code yet, so either can change without coordinating the other.
"""

from typing import Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# 32 characters of `secrets.token_urlsafe` carry about 190 bits; anything shorter
# is more likely a placeholder than a generated token.
MIN_TOKEN_LENGTH = 32


class DatabaseSettings(BaseSettings):
    """Only the database connection: enough for migrations and the CLI."""

    model_config = SettingsConfigDict(
        env_prefix="BACKOFFICE_",
        env_file=".env",
        extra="ignore",
        # Keeps raw values (connection strings, tokens) out of validation errors.
        hide_input_in_errors=True,
    )

    database_url: SecretStr

    @field_validator("database_url")
    @classmethod
    def _require_psycopg_driver(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith("postgresql+psycopg://"):
            raise ValueError("must start with postgresql+psycopg://")
        return value


class Settings(DatabaseSettings):
    """Settings for the backoffice process, validated once at startup."""

    # Two service tokens with disjoint scopes (see auth.py).
    agent_token: SecretStr
    admin_token: SecretStr
    readiness_timeout_seconds: float = Field(default=1.0, gt=0, le=10)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # Hard business limits. They hold even if the agent is fooled or buggy, and sit
    # well above the agent's own approval policy (credits over $10 need a human), so
    # they only ever stop requests the agent should never have made.
    max_single_credit_cents: int = Field(default=5000, gt=0)
    max_credit_cents_per_30_days: int = Field(default=10000, gt=0)
    plan_change_cooldown_days: int = Field(default=30, ge=0)
    # Appointment slots must start at least this far ahead to be listed or booked.
    min_booking_lead_minutes: int = Field(default=120, ge=0)
    # POST /v1/admin/reset deletes every sandbox. It is mounted only when this is
    # true, so a production-like deployment cannot wipe data by mistake.
    admin_reset_enabled: bool = False

    @field_validator("agent_token", "admin_token")
    @classmethod
    def _long_enough(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < MIN_TOKEN_LENGTH:
            raise ValueError(f"must be at least {MIN_TOKEN_LENGTH} characters")
        return value

    @model_validator(mode="after")
    def _tokens_differ(self) -> Self:
        # With equal tokens every agent caller would also hold the admin scope.
        if self.agent_token.get_secret_value() == self.admin_token.get_secret_value():
            raise ValueError("BACKOFFICE_AGENT_TOKEN and BACKOFFICE_ADMIN_TOKEN must differ")
        return self
