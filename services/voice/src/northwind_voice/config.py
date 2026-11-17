"""Voice worker settings, from the same `.env` as the API (ADR 0009)."""

from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class VoiceSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    # The LiveKit server the worker registers with: the API's values.
    livekit_url: str = "ws://127.0.0.1:7880"
    livekit_api_key: SecretStr | None = None
    livekit_api_secret: SecretStr | None = None
    # Must match the API's VOICE_AGENT_NAME: LiveKit sends only the jobs it names.
    voice_agent_name: str = "northwind-voice"
    # Where the worker reaches the API, as a client with the call's grant.
    voice_api_url: str = "http://127.0.0.1:8000"
    # "scripted" makes no speech calls (tests and local runs without a key).
    voice_speech_provider: Literal["openai", "scripted"] = "openai"
    voice_stt_model: str = "gpt-transcribe"
    voice_tts_model: str = "gpt-4o-mini-tts"
    voice_tts_voice: str = "marin"
    # Seconds after the customer stops before a tool's acknowledgement is spoken, if no
    # reply text has arrived (decision 45's budget).
    voice_ack_delay_seconds: float = Field(default=1.0, ge=0, le=10)
    # Seconds after the end of speech before the customer's turn ends. Longer than the
    # speech-to-text's final transcript (non-streaming, about 1.1 s measured): with
    # 0.5 s a turn was committed without its last sentence, which became a turn of its
    # own and cost a second agent turn (results/voice-latency/README.md).
    voice_min_endpointing_delay_seconds: float = Field(default=1.2, ge=0.1, le=5)
    openai_api_key: SecretStr | None = None
    log_level: str = "INFO"
    log_format: Literal["json", "text"] = "json"
    otel_exporter_otlp_endpoint: str | None = Field(
        default=None, alias="OTEL_EXPORTER_OTLP_ENDPOINT"
    )
