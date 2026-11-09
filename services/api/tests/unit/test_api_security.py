import hashlib
import uuid
from datetime import UTC, datetime

import pytest

from northwind_api.auth import ensure_role
from northwind_api.errors import ApiError
from northwind_api.models import Role
from northwind_api.security import (
    burn_password_check,
    hash_password,
    hash_session_token,
    new_session_token,
    password_needs_rehash,
    verify_password,
)
from northwind_api.sessions import Principal, normalize_email
from northwind_api.threads import can_read_thread


def test_session_tokens_are_long_random_and_url_safe() -> None:
    tokens = {new_session_token() for _ in range(100)}
    assert len(tokens) == 100
    for token in tokens:
        # 32 random bytes encode to 43 URL-safe base64 characters.
        assert len(token) == 43
        assert all(c.isalnum() or c in "-_" for c in token)


def test_token_hash_is_sha256_of_token() -> None:
    token = new_session_token()
    digest = hash_session_token(token)
    assert digest == hashlib.sha256(token.encode()).digest()
    assert len(digest) == 32
    assert hash_session_token(token) == digest


def test_password_hash_is_argon2id_and_verifies() -> None:
    hashed = hash_password("correct horse battery")
    assert hashed.startswith("$argon2id$")
    assert "correct horse battery" not in hashed
    assert verify_password(hashed, "correct horse battery")
    assert not password_needs_rehash(hashed)


def test_same_password_hashes_differently() -> None:
    # A random salt per hash: equal passwords are not visible as equal hashes.
    assert hash_password("same password") != hash_password("same password")


def test_wrong_password_does_not_verify() -> None:
    assert not verify_password(hash_password("right password"), "wrong password")


def test_malformed_hash_does_not_verify() -> None:
    assert not verify_password("not-a-hash", "anything")


def test_dummy_check_runs_without_error() -> None:
    burn_password_check("any password")


def test_email_normalization() -> None:
    assert normalize_email("  Op@Example.COM ") == "op@example.com"


def _principal(role: Role) -> Principal:
    return Principal(
        user_id=uuid.uuid4(),
        role=role,
        email=None,
        session_id=uuid.uuid4(),
        session_expires_at=datetime.now(UTC),
        backoffice_account_id=None,
        scenario=None,
    )


def test_role_check_allows_listed_role() -> None:
    ensure_role(_principal(Role.OPERATOR), frozenset({Role.OPERATOR}))


@pytest.mark.parametrize(
    ("role", "allowed"),
    [
        (Role.DEMO_CUSTOMER, {Role.OPERATOR}),
        (Role.OPERATOR, {Role.DEMO_CUSTOMER}),
    ],
)
def test_role_check_rejects_other_roles(role: Role, allowed: set[Role]) -> None:
    with pytest.raises(ApiError) as excinfo:
        ensure_role(_principal(role), frozenset(allowed))
    assert excinfo.value.status_code == 403
    assert excinfo.value.code == "forbidden"


def test_customer_can_read_only_own_threads() -> None:
    customer = _principal(Role.DEMO_CUSTOMER)
    assert can_read_thread(customer, customer.user_id)
    assert not can_read_thread(customer, uuid.uuid4())


def test_operator_can_read_any_thread() -> None:
    assert can_read_thread(_principal(Role.OPERATOR), uuid.uuid4())
