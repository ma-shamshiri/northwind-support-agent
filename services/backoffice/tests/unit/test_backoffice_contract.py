"""The committed OpenAPI document must match the live schema exactly."""

import json

from northwind_backoffice import contract


def test_live_schema_matches_the_committed_snapshot() -> None:
    committed = json.loads(contract.SNAPSHOT.read_text())
    # On failure: if the change is intended, run
    #   uv run northwind-backoffice export-openapi
    # and commit openapi.json with the change, so reviewers see the contract diff.
    assert contract.openapi() == committed


def test_snapshot_file_is_rendered_canonically() -> None:
    text = contract.SNAPSHOT.read_text()
    assert text == contract.render(json.loads(text))


def test_snapshot_covers_the_full_contract() -> None:
    paths = contract.openapi()["paths"]
    assert "/v1/admin/faults/{name}" in paths
    assert "/v1/admin/reset" in paths
    assert "/v1/accounts/{account_id}/credits" in paths
