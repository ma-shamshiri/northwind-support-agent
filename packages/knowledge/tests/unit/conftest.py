"""Fixtures for the knowledge unit tests."""

import pytest


@pytest.fixture(autouse=True)
def _no_openai_key(monkeypatch: pytest.MonkeyPatch) -> None:
    # No test calls OpenAI. Environment variables take precedence over .env in
    # pydantic-settings, so a real key in .env is never seen by tests.
    monkeypatch.setenv("OPENAI_API_KEY", "")
