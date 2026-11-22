import pytest
from pydantic import ValidationError

from agent_core import router
from northwind_api.config import Settings
from northwind_api.main import _voice_rooms
from northwind_api.voice import LiveKitRooms

DB_URL = "postgresql+psycopg://user:s3cret-db-pass@127.0.0.1:5432/app"
REDIS_URL = "redis://127.0.0.1:6379/0"
PROVISIONER = "provisioner-token-not-real-0123456789"
AGENT = "agent-token-not-real-0123456789"


def _settings(**overrides: object) -> Settings:
    """Valid settings with every required field, changed by `overrides`.

    The local `.env` is not read, so a newly required field fails here as it does in
    CI, where there is no `.env`.
    """
    values: dict[str, object] = {
        "database_url": DB_URL,
        "redis_url": REDIS_URL,
        "backoffice_url": "http://127.0.0.1:8001",
        "backoffice_provisioner_token": PROVISIONER,
        "backoffice_agent_token": AGENT,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def test_secrets_are_hidden_in_repr() -> None:
    settings = _settings()
    for secret in ("s3cret-db-pass", PROVISIONER, AGENT):
        assert secret not in repr(settings)
        assert secret not in str(settings.model_dump())
    assert settings.database_url.get_secret_value() == DB_URL


def test_rejects_url_without_psycopg_driver() -> None:
    with pytest.raises(ValidationError) as excinfo:
        _settings(database_url="postgresql://user:s3cret-db-pass@127.0.0.1:5432/app")
    # The rejected value contains a password and must not appear in the error.
    assert "s3cret-db-pass" not in str(excinfo.value)
    assert "postgresql+psycopg://" in str(excinfo.value)


def test_rejects_non_redis_url() -> None:
    with pytest.raises(ValidationError):
        _settings(redis_url="http://127.0.0.1:6379")


@pytest.mark.parametrize("timeout", [0, -1, 11])
def test_rejects_out_of_range_readiness_timeout(timeout: float) -> None:
    with pytest.raises(ValidationError):
        _settings(readiness_timeout_seconds=timeout)


@pytest.mark.parametrize(
    "origins",
    [
        ["http://localhost:3000", "https://app.example.com"],
        [],
    ],
)
def test_accepts_explicit_cors_origins(origins: list[str]) -> None:
    assert _settings(cors_allowed_origins=origins).cors_allowed_origins == origins


@pytest.mark.parametrize(
    "origin",
    ["*", "https://*.example.com", "https://app.example.com/", "app.example.com", "ftp://x.org"],
)
def test_rejects_wildcard_or_malformed_cors_origin(origin: str) -> None:
    with pytest.raises(ValidationError, match="is not an origin"):
        _settings(cors_allowed_origins=[origin])


def test_rejects_non_positive_session_ttl() -> None:
    with pytest.raises(ValidationError):
        _settings(demo_session_ttl_seconds=0)


@pytest.mark.parametrize(
    ("url", "normalized"),
    [
        ("http://127.0.0.1:8001", "http://127.0.0.1:8001"),
        ("https://bo.internal/", "https://bo.internal"),
    ],
)
def test_accepts_backoffice_base_url(url: str, normalized: str) -> None:
    assert _settings(backoffice_url=url).backoffice_url == normalized


@pytest.mark.parametrize("url", ["127.0.0.1:8001", "ftp://bo", "http://bo/v1", "http://"])
def test_rejects_malformed_backoffice_url(url: str) -> None:
    with pytest.raises(ValidationError, match="base URL"):
        _settings(backoffice_url=url)


@pytest.mark.parametrize("timeout", [0, 61])
def test_rejects_out_of_range_backoffice_timeout(timeout: float) -> None:
    with pytest.raises(ValidationError):
        _settings(backoffice_timeout_seconds=timeout)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("http://127.0.0.1:4318", "http://127.0.0.1:4318"),
        ("http://127.0.0.1:4318/", "http://127.0.0.1:4318"),
        ("", None),
    ],
)
def test_reads_the_standard_otlp_endpoint_variable(
    monkeypatch: pytest.MonkeyPatch, value: str, expected: str | None
) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", value)
    assert _settings().otel_exporter_otlp_endpoint == expected


def test_rejects_otlp_endpoint_with_a_path(monkeypatch: pytest.MonkeyPatch) -> None:
    # The exporters append /v1/traces and /v1/metrics themselves.
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:4318/v1/traces")
    with pytest.raises(ValidationError):
        _settings()


def test_a_fallback_model_must_have_passed_the_safety_suite() -> None:
    # No model is approved until its safety run is recorded (agent_core.router).
    with pytest.raises(ValidationError) as excinfo:
        _settings(agent_fallback_model="gemini-3.6-flash")
    assert "has not passed the safety suite" in str(excinfo.value)


def test_an_approved_fallback_model_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(
        router.SAFETY_APPROVED_FALLBACKS, "approved-model", "results/agent-eval/example"
    )
    assert _settings(agent_fallback_model="approved-model").agent_fallback_model == (
        "approved-model"
    )


def test_an_empty_fallback_model_means_none() -> None:
    assert _settings(agent_fallback_model="").agent_fallback_model is None


@pytest.mark.parametrize(
    ("public_url", "browser_url"),
    [
        (None, "ws://127.0.0.1:7880"),
        ("", "ws://127.0.0.1:7880"),
        ("ws://livekit.northwind.localhost:8080", "ws://livekit.northwind.localhost:8080"),
    ],
)
def test_browsers_get_the_public_livekit_url_and_the_api_keeps_its_own(
    public_url: str | None, browser_url: str
) -> None:
    settings = _settings(
        livekit_url="ws://127.0.0.1:7880",
        livekit_public_url=public_url,
        livekit_api_key="livekit-key",
        livekit_api_secret="livekit-secret-not-real-0123456789",
    )
    rooms = _voice_rooms(settings)
    assert isinstance(rooms, LiveKitRooms)
    assert rooms.url == browser_url
    # The server-to-server calls (dispatch) always go to LIVEKIT_URL, over HTTP.
    assert rooms._http_url == "http://127.0.0.1:7880"
