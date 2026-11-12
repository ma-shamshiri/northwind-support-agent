"""Backoffice settings, read from `BACKOFFICE_*` environment variables and `.env`.

Every variable carries the `BACKOFFICE_` prefix: both services read the same local
`.env`, and unprefixed names such as `DATABASE_URL` already belong to the API.

The validators repeat some of the API's (northwind_api.config) on purpose: the two
services share no code yet, so either can change without coordinating the other.
"""

import re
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

    # Three service tokens with separate scopes (see auth.py).
    agent_token: SecretStr
    admin_token: SecretStr
    provisioner_token: SecretStr
    readiness_timeout_seconds: float = Field(default=1.0, gt=0, le=10)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # json: one JSON object per line with trace IDs (northwind_observability.logs);
    # text: the plain format, for reading in a terminal. Both are redacted.
    log_format: Literal["json", "text"] = "json"
    # Base URL of an OTLP/HTTP receiver, such as the local OpenTelemetry Collector
    # (http://127.0.0.1:4318). The standard OpenTelemetry variable name, shared by all
    # services. Unset: traces and metrics are recorded but not exported.
    otel_exporter_otlp_endpoint: str | None = Field(
        default=None, validation_alias="OTEL_EXPORTER_OTLP_ENDPOINT"
    )
    # Hard business limits. They hold even if the agent is fooled or buggy, and sit
    # well above the agent's own approval policy (credits over $10 need a human;
    # agent_core.policy), so they only ever stop requests the agent should never make.
    max_single_credit_cents: int = Field(default=5000, gt=0)
    max_credit_cents_per_30_days: int = Field(default=10000, gt=0)
    plan_change_cooldown_days: int = Field(default=30, ge=0)
    # Appointment slots must start at least this far ahead to be listed or booked.
    min_booking_lead_minutes: int = Field(default=120, ge=0)
    # POST /v1/admin/reset deletes every sandbox. It is mounted only when this is
    # true, so a production-like deployment cannot wipe data by mistake.
    admin_reset_enabled: bool = False
    # Fault injection for reliability testing (faults.py). Off unless set to true;
    # when off, no fault code is mounted or called. Rules live in Redis so that every
    # replica applies the same rules, so Redis is needed only when this is on.
    fault_injection_enabled: bool = False
    redis_url: SecretStr | None = None
    # Upper bound for the "hang" mode, so a hung request cannot hold a worker forever.
    fault_max_hang_seconds: float = Field(default=60.0, gt=0, le=600)
    # Idempotency keys older than this are deleted, hourly (idempotency.py). The
    # contract promises at least 7 days.
    idempotency_retention_days: int = Field(default=7, ge=7, le=365)
    idempotency_purge_interval_seconds: float = Field(default=3600.0, ge=60)

    @field_validator("agent_token", "admin_token", "provisioner_token")
    @classmethod
    def _long_enough(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < MIN_TOKEN_LENGTH:
            raise ValueError(f"must be at least {MIN_TOKEN_LENGTH} characters")
        return value

    @field_validator("otel_exporter_otlp_endpoint")
    @classmethod
    def _otlp_endpoint(cls, value: str | None) -> str | None:
        if not value:
            return None
        if not re.fullmatch(r"https?://[^\s/]+/?", value):
            raise ValueError("must be an http:// or https:// base URL without a path")
        return value.rstrip("/")

    @field_validator("redis_url")
    @classmethod
    def _require_redis_scheme(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().startswith(("redis://", "rediss://")):
            raise ValueError("must start with redis:// or rediss://")
        return value

    @model_validator(mode="after")
    def _redis_when_faults_enabled(self) -> Self:
        if self.fault_injection_enabled and self.redis_url is None:
            raise ValueError("BACKOFFICE_REDIS_URL is required when fault injection is enabled")
        return self

    @model_validator(mode="after")
    def _tokens_differ(self) -> Self:
        # With equal tokens one caller would hold two scopes, for example an agent
        # caller would also hold the admin scope.
        tokens = {
            "BACKOFFICE_AGENT_TOKEN": self.agent_token.get_secret_value(),
            "BACKOFFICE_ADMIN_TOKEN": self.admin_token.get_secret_value(),
            "BACKOFFICE_PROVISIONER_TOKEN": self.provisioner_token.get_secret_value(),
        }
        if len(set(tokens.values())) < len(tokens):
            raise ValueError(f"{', '.join(tokens)} must all differ")
        return self
