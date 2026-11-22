"""Creates or updates the cluster's Secrets from `.env`, without printing or storing a
value.

    uv run python deploy/k8s/create_secrets.py [--env-file .env] [--namespace northwind]

Reads only the variables listed below. Connection URLs keep their credentials and
database names but point at the services in the cluster (`postgres:5432`,
`redis:6379`) instead of the laptop's Compose ports. The manifests go to
`kubectl apply -f -` on standard input, so values reach neither a file nor the
terminal; the output names each Secret and its keys only. Each service gets its own
Secret with only the keys it reads (least privilege), and a Secret named here is
replaced as a whole, so a key removed from `.env` disappears from the cluster too.

The cloud plan replaces this script (ADR 0010).
"""

import argparse
import json
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

from dotenv import dotenv_values

POSTGRES_HOST = "postgres:5432"
REDIS_HOST = "redis:6379"
LABELS = {
    "app.kubernetes.io/part-of": "northwind",
    "app.kubernetes.io/managed-by": "create-secrets",
}

Secrets = dict[str, dict[str, str]]


class SecretsError(Exception):
    """A problem with `.env`, described by variable names only."""


def _required(env: Mapping[str, str | None], name: str) -> str:
    value = env.get(name)
    if not value:
        raise SecretsError(f"{name} is not set in the env file")
    return value


def _rehost(url: str, host: str, name: str) -> str:
    """The same URL with the host and port replaced; credentials and path unchanged."""
    parts = urlsplit(url)
    if not parts.hostname:
        raise SecretsError(f"{name} is not a URL with a host")
    userinfo, at, _ = parts.netloc.rpartition("@")
    return urlunsplit(parts._replace(netloc=f"{userinfo}{at}{host}"))


def _postgres_url(env: Mapping[str, str | None], name: str) -> str:
    url = _required(env, name)
    # The cluster's Postgres has one role, created from POSTGRES_USER and
    # POSTGRES_PASSWORD; a URL with other credentials could never connect.
    parts = urlsplit(url)
    if unquote(parts.username or "") != _required(env, "POSTGRES_USER") or unquote(
        parts.password or ""
    ) != _required(env, "POSTGRES_PASSWORD"):
        raise SecretsError(f"{name} must use POSTGRES_USER and POSTGRES_PASSWORD")
    return _rehost(url, POSTGRES_HOST, name)


def _optional(env: Mapping[str, str | None], *names: str) -> dict[str, str]:
    return {name: value for name in names if (value := env.get(name))}


def build_secrets(env: Mapping[str, str | None]) -> Secrets:
    redis_url = _rehost(_required(env, "REDIS_URL"), REDIS_HOST, "REDIS_URL")
    backoffice_redis = env.get("BACKOFFICE_REDIS_URL")
    tokens = {
        name: _required(env, name)
        for name in ("BACKOFFICE_AGENT_TOKEN", "BACKOFFICE_PROVISIONER_TOKEN")
    }
    livekit = _optional(env, "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET")
    secrets: Secrets = {
        "northwind-postgres": {
            name: _required(env, name)
            for name in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB")
        },
        # Read by the API, the worker (the same settings) and their Jobs.
        "northwind-api": {
            "DATABASE_URL": _postgres_url(env, "DATABASE_URL"),
            "REDIS_URL": redis_url,
            **tokens,
            **_optional(env, "OPENAI_API_KEY"),
            **livekit,
        },
        "northwind-backoffice": {
            "BACKOFFICE_DATABASE_URL": _postgres_url(env, "BACKOFFICE_DATABASE_URL"),
            # Fault-injection rules; the backoffice's own Redis database (decision 28).
            "BACKOFFICE_REDIS_URL": (
                _rehost(backoffice_redis, REDIS_HOST, "BACKOFFICE_REDIS_URL")
                if backoffice_redis
                else f"redis://{REDIS_HOST}/1"
            ),
            **tokens,
            "BACKOFFICE_ADMIN_TOKEN": _required(env, "BACKOFFICE_ADMIN_TOKEN"),
        },
        "northwind-operator": {
            name: _required(env, name) for name in ("OPERATOR_EMAIL", "OPERATOR_PASSWORD")
        },
    }
    if len(livekit) == 2:
        secrets["northwind-voice"] = {**livekit, **_optional(env, "OPENAI_API_KEY")}
        # The server's key list, in its own `key: secret` format (compose.yaml).
        secrets["northwind-livekit"] = {
            "LIVEKIT_KEYS": f"{livekit['LIVEKIT_API_KEY']}: {livekit['LIVEKIT_API_SECRET']}"
        }
    return secrets


def manifest(secrets: Secrets, namespace: str) -> str:
    items = [
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": name, "namespace": namespace, "labels": LABELS},
            "type": "Opaque",
            "stringData": data,
        }
        for name, data in secrets.items()
    ]
    return json.dumps({"apiVersion": "v1", "kind": "List", "items": items})


def summary(secrets: Secrets) -> str:
    """Secret names and key names: never a value."""
    return "\n".join(f"{name}: {', '.join(sorted(data))}" for name, data in secrets.items())


def _kubectl_apply(document: str) -> int:
    # The values travel on standard input only; kubectl's own output names objects.
    return subprocess.run(
        ["kubectl", "apply", "-f", "-"],  # noqa: S607
        input=document,
        text=True,
        check=False,
    ).returncode


def main(argv: list[str] | None = None, apply: Callable[[str], int] = _kubectl_apply) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--namespace", default="northwind")
    args = parser.parse_args(argv)
    if not args.env_file.is_file():
        sys.stderr.write(f"{args.env_file} not found\n")
        return 2
    try:
        secrets = build_secrets(dotenv_values(args.env_file))
    except SecretsError as exc:
        sys.stderr.write(f"{exc}\n")
        return 2
    status = apply(manifest(secrets, args.namespace))
    if status == 0:
        sys.stdout.write(summary(secrets) + "\n")
    return status


if __name__ == "__main__":
    sys.exit(main())
