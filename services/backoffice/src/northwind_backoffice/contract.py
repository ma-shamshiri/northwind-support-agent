"""The backoffice's public HTTP contract as an OpenAPI document.

`services/backoffice/openapi.json` is committed, and a test fails when the live schema
differs from it, so every contract change is deliberate and shows up in review as a
diff of that file. Regenerate it after an intended change:

    uv run northwind-backoffice export-openapi

The document is built with every optional route mounted (fault injection, reset), so
it describes the full contract, not just what one configuration exposes.
"""

import json
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from northwind_backoffice.config import Settings
from northwind_backoffice.main import create_app

SNAPSHOT = Path(__file__).resolve().parents[2] / "openapi.json"


def _contract_settings() -> Settings:
    # Placeholders only: building the app and its schema opens no connection.
    return Settings.model_validate(
        {
            "database_url": SecretStr("postgresql+psycopg://contract@127.0.0.1:1/contract"),
            "redis_url": SecretStr("redis://127.0.0.1:1/0"),
            "agent_token": SecretStr("a" * 32),
            "admin_token": SecretStr("b" * 32),
            "provisioner_token": SecretStr("c" * 32),
            "fault_injection_enabled": True,
            "admin_reset_enabled": True,
        }
    )


def openapi() -> dict[str, Any]:
    schema: dict[str, Any] = create_app(_contract_settings()).openapi()
    return schema


def render(schema: dict[str, Any]) -> str:
    """Stable text: sorted keys, two-space indent, trailing newline."""
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
