"""Application settings, read from environment variables and `.env`."""

import re
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from agent_core.router import SAFETY_APPROVED_FALLBACKS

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
    # json: one JSON object per line with trace IDs (northwind_observability.logs);
    # text: the plain format, for reading in a terminal. Both are redacted.
    log_format: Literal["json", "text"] = "json"
    # Base URL of an OTLP/HTTP receiver, such as the local OpenTelemetry Collector
    # (http://127.0.0.1:4318). The standard OpenTelemetry variable name, shared by all
    # services. Unset: traces and metrics are recorded but not exported.
    otel_exporter_otlp_endpoint: str | None = Field(
        default=None, validation_alias="OTEL_EXPORTER_OTLP_ENDPOINT"
    )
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
    # Timeout for each backoffice request attempt, shortened to what the turn has left;
    # connecting gets at most 2 seconds. Retries: agent_core.resilience.
    backoffice_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    backoffice_agent_token: SecretStr

    # The agent (M5). Without an OpenAI key the API still starts, but posting a message
    # returns 503 agent_unavailable. Tests inject a scripted model instead.
    # Rate limits (token buckets) and budgets (northwind_api.limits). Off: no rate
    # limits or token budgets (the kill switch always applies).
    rate_limits_enabled: bool = True
    # Demo sessions per client IP: a burst of 5, then one every 10 minutes.
    rate_limit_demo_sessions_burst: int = Field(default=5, ge=1)
    rate_limit_demo_sessions_per_hour: float = Field(default=6.0, gt=0)
    # Messages per session: a burst of 6, then one every 20 seconds.
    rate_limit_messages_burst: int = Field(default=6, ge=1)
    rate_limit_messages_per_minute: float = Field(default=3.0, gt=0)
    # Model tokens (input and output): per session, and per client IP per UTC day.
    token_budget_per_session: int = Field(default=200_000, ge=1)
    token_budget_per_ip_per_day: int = Field(default=500_000, ge=1)
    # The kill switch: no model call once today's (UTC) spending reaches this.
    spend_daily_limit_usd: float = Field(default=2.0, ge=0)
    # Prefix of the limit keys in Redis, so tests and deployments sharing one Redis
    # keep separate counters.
    limits_key_prefix: str = "limits"
    # Google Gemini API key, for the fallback chat model (milestone D). Optional.
    google_api_key: SecretStr | None = None
    # A chat model of another provider for when the primary fails (agent_core.router).
    # Only a model that passed the safety suite may be set (SAFETY_APPROVED_FALLBACKS).
    agent_fallback_model: str | None = None
    openai_api_key: SecretStr | None = None
    # Canned conversations and keyword search instead of OpenAI (demo.py), for building
    # and showing the frontend at no cost. Never for real customers: the key is then
    # ignored, a warning is logged at startup and GET /v1/config reports the mode.
    agent_scripted_demo: bool = False
    # Chosen by the M5 smoke run's pre-registered rule (decision 9, ADR 0004); M8
    # revisits it with a proper evaluation.
    agent_model: str = "gpt-6.1-sol"
    # Reasoning models: how much they think before answering; reasoning tokens are
    # billed as output. None leaves the provider's default.
    agent_reasoning_effort: Literal["none", "low", "medium", "high"] | None = "low"
    # Unset by default: reasoning models may reject a temperature.
    agent_temperature: float | None = Field(default=None, ge=0, le=2)
    # Caps every model call, so a confused model cannot run up cost.
    agent_max_output_tokens: int = Field(default=2000, gt=0, le=32_000)
    agent_max_model_calls: int = Field(default=6, ge=2, le=12)
    # Run the common read tools before the first model call (milestone E). Off until
    # the pre-registered rule in evals/latency/criteria.md says otherwise.
    agent_prefetch: bool = False
    # The whole turn, including resuming an unfinished one; then the customer gets an
    # apology and the failure is logged.
    agent_turn_timeout_seconds: float = Field(default=60.0, gt=0, le=300)
    # One model request. One retry only: the retry policy for providers is M10's.
    agent_model_timeout_seconds: float = Field(default=30.0, gt=0, le=120)
    agent_model_max_retries: int = Field(default=1, ge=0, le=3)

    # How long a turn's events stay in Redis for clients that reconnect, renewed with
    # every event (milestone A). Shortened to two minutes once the turn has ended.
    # Without the buffer, a reconnecting client gets the stored reply from Postgres.
    stream_buffer_ttl_seconds: int = Field(default=600, ge=120, le=86_400)
    # The lease on a running turn (runner.py): renewed every third of this; once it
    # has run out, another process may take the turn over. Shorter means faster
    # recovery after a crash, at the cost of more renewals.
    turn_lease_seconds: float = Field(default=15.0, gt=0, le=120)
    # At shutdown, how long running turns get to finish before they are stopped and
    # their leases released for another process. Keep it below the platform's own
    # limit (Kubernetes: terminationGracePeriodSeconds, 30 by default).
    shutdown_grace_seconds: float = Field(default=20.0, ge=0, le=300)

    # Action requests (milestone B, actions.py). A proposal the customer has not
    # confirmed expires after this: slots fill and the context goes stale.
    action_confirmation_ttl_seconds: int = Field(default=1800, ge=60, le=86_400)
    # A confirmed request waiting for an operator expires after this; the knowledge
    # base tells customers a colleague reviews these within a few hours.
    action_approval_ttl_seconds: int = Field(default=86_400, ge=60, le=7 * 86_400)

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

    @field_validator("otel_exporter_otlp_endpoint")
    @classmethod
    def _otlp_endpoint(cls, value: str | None) -> str | None:
        if not value:
            return None
        if not re.fullmatch(r"https?://[^\s/]+/?", value):
            raise ValueError("must be an http:// or https:// base URL without a path")
        return value.rstrip("/")

    @field_validator("agent_fallback_model")
    @classmethod
    def _fallback_passed_the_safety_suite(cls, value: str | None) -> str | None:
        if not value:
            return None
        if value not in SAFETY_APPROVED_FALLBACKS:
            raise ValueError(
                f"{value} has not passed the safety suite as a fallback"
                " (agent_core.router.SAFETY_APPROVED_FALLBACKS)"
            )
        return value

    @field_validator("openai_api_key", "google_api_key")
    @classmethod
    def _empty_key_is_unset(cls, value: SecretStr | None) -> SecretStr | None:
        # OPENAI_API_KEY= in .env means "no key", not an empty key.
        return value if value is not None and value.get_secret_value() else None

    # Voice (milestone E, ADR 0009). Without the LiveKit settings, starting a call
    # answers 503 and everything else works. The URL is the LiveKit server's WebSocket
    # address, for the browser and (as HTTP) for the API's server calls.
    livekit_url: str | None = None
    # The address browsers are given instead, where it differs from the API's own: in
    # the local cluster the API reaches ws://livekit:7880 and browsers the ingress
    # (deploy/k8s). Unset, browsers get livekit_url.
    livekit_public_url: str | None = None
    livekit_api_key: SecretStr | None = None
    livekit_api_secret: SecretStr | None = None
    # The name the voice worker registers with; LiveKit dispatches it only when asked.
    voice_agent_name: str = "northwind-voice"
    # How long a call's grant lasts at most (never past the session it came from).
    voice_grant_ttl_seconds: int = Field(default=1800, gt=0, le=7200)

    @field_validator("redis_url")
    @classmethod
    def _require_redis_scheme(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith(("redis://", "rediss://")):
            raise ValueError("must start with redis:// or rediss://")
        return value
