"""The backoffice client against the committed contract, services/backoffice/openapi.json.

Offline: compares the client's route declarations (backoffice.ROUTES) and pydantic
models with the snapshot, which the backoffice's own test keeps equal to the live
schema. A change on either side that breaks the client fails here, in review.

Rules:
- every declared route exists with its method, success status and query parameters;
- every response field the client reads exists with the same type, and is required
  by the server whenever the client requires it;
- every request field the client sends exists with the same type, and the client sends
  every field the server requires;
- enum values match exactly.

The tamper tests prove the check catches drift, so it cannot pass vacuously.
"""

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from agent_core.backoffice import ROUTES, Route

SNAPSHOT = Path(__file__).resolve().parents[4] / "services" / "backoffice" / "openapi.json"

Schema = dict[str, Any]


class _Resolver:
    """Follows `$ref` links into the document's definitions."""

    def __init__(self, definitions: dict[str, Schema]) -> None:
        self._definitions = definitions

    def resolve(self, schema: Schema) -> Schema:
        while "$ref" in schema:
            schema = self._definitions[schema["$ref"].rsplit("/", 1)[-1]]
        return schema


def _shape(schema: Schema, resolver: _Resolver) -> Any:
    """A comparable description of a schema's type, ignoring titles and limits.
    Objects are compared field by field separately, so they reduce to a marker."""
    schema = resolver.resolve(schema)
    if "anyOf" in schema:
        options = [resolver.resolve(option) for option in schema["anyOf"]]
        non_null = [option for option in options if option.get("type") != "null"]
        if len(non_null) == 1 and len(options) == 2:
            return ("nullable", _shape(non_null[0], resolver))
        return ("anyOf", tuple(_shape(option, resolver) for option in options))
    if "enum" in schema:
        return ("enum", frozenset(schema["enum"]))
    kind = schema.get("type")
    if kind == "array":
        return ("array", _shape(schema["items"], resolver))
    if kind == "object":
        return ("object",)
    return (kind, schema.get("format"))


def _compare_objects(
    where: str,
    client: Schema,
    client_resolver: _Resolver,
    server: Schema,
    server_resolver: _Resolver,
    *,
    sending: bool,
) -> list[str]:
    client = client_resolver.resolve(client)
    server = server_resolver.resolve(server)
    problems: list[str] = []
    client_fields: dict[str, Schema] = client.get("properties", {})
    server_fields: dict[str, Schema] = server.get("properties", {})
    client_required = set(client.get("required", []))
    server_required = set(server.get("required", []))
    for name, field in client_fields.items():
        if name not in server_fields:
            problems.append(f"{where}.{name}: not in the contract")
            continue
        theirs = server_fields[name]
        if _shape(field, client_resolver) != _shape(theirs, server_resolver):
            problems.append(
                f"{where}.{name}: client {_shape(field, client_resolver)}"
                f" != contract {_shape(theirs, server_resolver)}"
            )
            continue
        if not sending and name in client_required and name not in server_required:
            problems.append(f"{where}.{name}: client requires it, contract may omit it")
        nested_client = _object_inside(field, client_resolver)
        nested_server = _object_inside(theirs, server_resolver)
        if nested_client is not None and nested_server is not None:
            problems += _compare_objects(
                f"{where}.{name}",
                nested_client,
                client_resolver,
                nested_server,
                server_resolver,
                sending=sending,
            )
    if sending:
        problems += [
            f"{where}.{name}: required by the contract, not sent by the client"
            for name in sorted(server_required - set(client_fields))
        ]
    return problems


def _object_inside(schema: Schema, resolver: _Resolver) -> Schema | None:
    """The object schema of a field that is an object, a list of objects, or nullable."""
    schema = resolver.resolve(schema)
    if schema.get("type") == "array":
        return _object_inside(schema["items"], resolver)
    if "anyOf" in schema:
        for option in schema["anyOf"]:
            found = _object_inside(option, resolver)
            if found is not None:
                return found
        return None
    return schema if schema.get("type") == "object" else None


def _client_schema(model: type[BaseModel]) -> tuple[Schema, _Resolver]:
    schema = model.model_json_schema()
    return schema, _Resolver(schema.get("$defs", {}))


def _json_body(container: Schema) -> Schema:
    schema: Schema = container["content"]["application/json"]["schema"]
    return schema


def contract_problems(document: Schema) -> list[str]:
    server_resolver = _Resolver(document["components"]["schemas"])
    problems: list[str] = []
    for name, route in ROUTES.items():
        problems += _route_problems(name, route, document, server_resolver)
    return problems


def _route_problems(
    name: str, route: Route, document: Schema, server_resolver: _Resolver
) -> list[str]:
    operation = document["paths"].get(route.path, {}).get(route.method.lower())
    if operation is None:
        return [f"{name}: {route.method} {route.path} is not in the contract"]
    problems: list[str] = []
    response = operation["responses"].get(str(route.success))
    if response is None:
        problems.append(f"{name}: the contract has no {route.success} response")
    else:
        server = server_resolver.resolve(_json_body(response))
        if route.many:
            if server.get("type") != "array":
                problems.append(f"{name}: the contract returns one item, the client expects a list")
                return problems
            server = server["items"]
        elif server.get("type") == "array":
            problems.append(f"{name}: the contract returns a list, the client expects one item")
            return problems
        client, client_resolver = _client_schema(route.response)
        problems += _compare_objects(
            f"{name} response", client, client_resolver, server, server_resolver, sending=False
        )
    query = {p["name"] for p in operation.get("parameters", []) if p["in"] == "query"}
    problems += [
        f"{name}: query parameter {param!r} is not in the contract"
        for param in route.query
        if param not in query
    ]
    body = operation.get("requestBody")
    if route.request is None:
        if body is not None and body.get("required"):
            problems.append(f"{name}: the contract requires a body the client does not send")
    elif body is None:
        problems.append(f"{name}: the client sends a body the contract does not accept")
    else:
        client, client_resolver = _client_schema(route.request)
        problems += _compare_objects(
            f"{name} request",
            client,
            client_resolver,
            _json_body(body),
            server_resolver,
            sending=True,
        )
    return problems


@pytest.fixture(scope="module")
def document() -> Schema:
    loaded: Schema = json.loads(SNAPSHOT.read_text())
    return loaded


def test_client_matches_the_committed_contract(document: Schema) -> None:
    assert contract_problems(document) == []


def test_every_agent_route_in_the_contract_is_covered(document: Schema) -> None:
    """Every business route is declared, so a new one cannot be forgotten silently."""
    declared = {(route.method, route.path) for route in ROUTES.values()}
    in_contract = {
        (method.upper(), path)
        for path, operations in document["paths"].items()
        if path.startswith("/v1/") and not path.startswith("/v1/admin")
        for method in operations
    }
    assert in_contract == declared


def _schemas(document: Schema) -> dict[str, Schema]:
    schemas: dict[str, Schema] = document["components"]["schemas"]
    return schemas


def _rename_field(document: Schema) -> None:
    credit = _schemas(document)["CreditOut"]
    credit["properties"]["amount"] = credit["properties"].pop("amount_cents")
    credit["required"] = ["amount" if f == "amount_cents" else f for f in credit["required"]]


def _change_type(document: Schema) -> None:
    _schemas(document)["PlanOut"]["properties"]["monthly_price_cents"] = {"type": "string"}


def _make_optional(document: Schema) -> None:
    _schemas(document)["AccountOut"]["required"].remove("customer_name")


def _add_enum_value(document: Schema) -> None:
    _schemas(document)["CreditReason"]["enum"].append("loyalty")


def _require_new_request_field(document: Schema) -> None:
    request = _schemas(document)["ChangePlanRequest"]
    request["properties"]["effective_on"] = {"type": "string", "format": "date"}
    request["required"].append("effective_on")


def _move_route(document: Schema) -> None:
    paths = document["paths"]
    paths["/v1/accounts/{account_id}/credit-notes"] = paths.pop("/v1/accounts/{account_id}/credits")


def _change_status(document: Schema) -> None:
    responses = document["paths"]["/v1/accounts/{account_id}/plan-changes"]["post"]["responses"]
    responses["200"] = responses.pop("201")


def _rename_query(document: Schema) -> None:
    path = "/v1/accounts/{account_id}/devices/{device_id}/connection-events"
    for parameter in document["paths"][path]["get"]["parameters"]:
        if parameter["name"] == "since":
            parameter["name"] = "from"


def _nested_field(document: Schema) -> None:
    del _schemas(document)["InvoiceLineOut"]["properties"]["amount_cents"]


@pytest.mark.parametrize(
    ("tamper", "expected"),
    [
        (_rename_field, "credits.issue response.amount_cents: not in the contract"),
        (_change_type, "monthly_price_cents: client ('integer', None)"),
        (_make_optional, "accounts.get response.customer_name: client requires it"),
        (_add_enum_value, "reason_code: client ('enum'"),
        (_require_new_request_field, "plans.change request.effective_on: required by the contract"),
        (_move_route, "credits.list: GET /v1/accounts/{account_id}/credits is not in"),
        (_change_status, "plans.change: the contract has no 201 response"),
        (_rename_query, "devices.events: query parameter 'since' is not in the contract"),
        (_nested_field, "invoices.list response.lines.amount_cents: not in the contract"),
    ],
)
def test_drift_is_detected(document: Schema, tamper: Any, expected: str) -> None:
    tampered = copy.deepcopy(document)
    tamper(tampered)
    problems = contract_problems(tampered)
    assert any(expected in problem for problem in problems), problems
