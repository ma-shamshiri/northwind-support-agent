"""Settings for the knowledge commands, read from environment variables and `.env`.

The knowledge tables live in the API's database, so the same DATABASE_URL is used.
OPENAI_API_KEY is optional: only commands that call OpenAI need it, and they fail
with a clear message when it is missing.
"""

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class KnowledgeSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    database_url: SecretStr
    openai_api_key: SecretStr | None = None

    @field_validator("database_url")
    @classmethod
    def _require_psycopg_driver(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith("postgresql+psycopg://"):
            raise ValueError("must start with postgresql+psycopg://")
        return value

    @field_validator("openai_api_key")
    @classmethod
    def _empty_means_unset(cls, value: SecretStr | None) -> SecretStr | None:
        # An empty value (as in tests, which blank it) counts as not set.
        if value is not None and not value.get_secret_value().strip():
            return None
        return value
