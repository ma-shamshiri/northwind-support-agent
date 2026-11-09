"""Which scenario a demo session gets: evaluation-only scenarios never by chance."""

import httpx
import pytest
from pydantic import SecretStr

from northwind_api.sandboxes import SandboxProvisioner, UnknownScenarioError

LISTING = [
    {"name": "evening_disconnects", "description": "x", "random_choice": True},
    {"name": "billing_question", "description": "x", "random_choice": True},
    {"name": "injected_name", "description": "x", "random_choice": False},
    {"name": "injected_invoice", "description": "x", "random_choice": False},
]


def _provisioner() -> SandboxProvisioner:
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=LISTING))
    http = httpx.AsyncClient(transport=transport, base_url="http://backoffice.test")
    return SandboxProvisioner(http, SecretStr("token"))


async def test_a_random_scenario_is_never_an_evaluation_only_one() -> None:
    provisioner = _provisioner()
    picks = {await provisioner.choose(None) for _ in range(200)}
    assert picks == {"evening_disconnects", "billing_question"}


async def test_an_evaluation_scenario_can_still_be_requested_by_name() -> None:
    provisioner = _provisioner()
    assert await provisioner.choose("injected_name") == "injected_name"
    with pytest.raises(UnknownScenarioError):
        await provisioner.choose("tv_bundles")
