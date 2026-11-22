"""The cluster's Secrets from `.env`: URLs pointed at the cluster's services, each
service with only its keys, and no value ever in the output or on disk."""

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "create_secrets.py"


def _load() -> ModuleType:
    # A script, not a package: loaded from its path.
    spec = importlib.util.spec_from_file_location("create_secrets", SCRIPT)
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cs = _load()

PASSWORD = "p%40ss-Wo7d-x9"  # percent-encoded in URLs, as .env.example says
ENV = {
    "POSTGRES_USER": "northwind",
    "POSTGRES_PASSWORD": "p@ss-Wo7d-x9",
    "POSTGRES_DB": "northwind",
    "DATABASE_URL": f"postgresql+psycopg://northwind:{PASSWORD}@127.0.0.1:55432/northwind",
    "BACKOFFICE_DATABASE_URL": (
        f"postgresql+psycopg://northwind:{PASSWORD}@127.0.0.1:55432/northwind_backoffice"
    ),
    "REDIS_URL": "redis://127.0.0.1:6379/0",
    "BACKOFFICE_AGENT_TOKEN": "agent-token-value-0123456789abcdef0123",
    "BACKOFFICE_PROVISIONER_TOKEN": "provisioner-token-value-0123456789abcd",
    "BACKOFFICE_ADMIN_TOKEN": "admin-token-value-0123456789abcdef01234",
    "OPENAI_API_KEY": "sk-test-openai-value-0123456789",
    "LIVEKIT_API_KEY": "livekit-key-value",
    "LIVEKIT_API_SECRET": "livekit-secret-value-0123456789abcdef",
    "OPERATOR_EMAIL": "operator@example.com",
    "OPERATOR_PASSWORD": "operator-password-value",
    "UNRELATED_SETTING": "not-copied-anywhere",
}
VALUES = [v for k, v in ENV.items() if k not in ("POSTGRES_USER", "POSTGRES_DB")]


def test_urls_point_at_the_cluster_and_keep_credentials_and_database() -> None:
    secrets = cs.build_secrets(ENV)
    api, backoffice = secrets["northwind-api"], secrets["northwind-backoffice"]
    assert (
        api["DATABASE_URL"] == f"postgresql+psycopg://northwind:{PASSWORD}@postgres:5432/northwind"
    )
    assert backoffice["BACKOFFICE_DATABASE_URL"].endswith("@postgres:5432/northwind_backoffice")
    assert api["REDIS_URL"] == "redis://redis:6379/0"
    assert backoffice["BACKOFFICE_REDIS_URL"] == "redis://redis:6379/1"


def test_each_service_gets_only_its_keys() -> None:
    secrets = cs.build_secrets(ENV)
    assert "BACKOFFICE_ADMIN_TOKEN" not in secrets["northwind-api"]
    assert "OPERATOR_PASSWORD" not in secrets["northwind-api"]
    assert "OPENAI_API_KEY" not in secrets["northwind-backoffice"]
    assert secrets["northwind-livekit"] == {
        "LIVEKIT_KEYS": "livekit-key-value: livekit-secret-value-0123456789abcdef"
    }
    every_key = {key for data in secrets.values() for key in data}
    assert "UNRELATED_SETTING" not in every_key


def test_voice_secrets_only_with_both_livekit_keys() -> None:
    env = {k: v for k, v in ENV.items() if k != "LIVEKIT_API_SECRET"}
    secrets = cs.build_secrets(env)
    assert "northwind-voice" not in secrets
    assert "northwind-livekit" not in secrets


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"BACKOFFICE_AGENT_TOKEN": ""}, "BACKOFFICE_AGENT_TOKEN is not set"),
        (
            {"DATABASE_URL": "postgresql+psycopg://other:x@127.0.0.1:55432/northwind"},
            "DATABASE_URL must use POSTGRES_USER and POSTGRES_PASSWORD",
        ),
        ({"REDIS_URL": "not a url"}, "REDIS_URL is not a URL with a host"),
    ],
)
def test_problems_are_named_without_values(change: dict[str, str], message: str) -> None:
    with pytest.raises(cs.SecretsError) as raised:
        cs.build_secrets(ENV | change)
    assert message in str(raised.value)
    assert not any(value in str(raised.value) for value in VALUES)


def test_values_go_to_kubectl_only_and_the_output_names_keys(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("".join(f"{k}={v}\n" for k, v in ENV.items()))
    before = set(tmp_path.iterdir())
    sent: list[str] = []

    def apply(document: str) -> int:
        sent.append(document)
        return 0

    status = cs.main(["--env-file", str(env_file)], apply=apply)

    assert status == 0
    document = json.loads(sent[0])
    assert {item["metadata"]["namespace"] for item in document["items"]} == {"northwind"}
    out = capsys.readouterr()
    assert "northwind-api: BACKOFFICE_AGENT_TOKEN" in out.out
    assert not any(value in out.out + out.err for value in VALUES)
    assert set(tmp_path.iterdir()) == before  # nothing written
