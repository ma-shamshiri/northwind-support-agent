"""Database-level guarantees: constraints hold even if application code has a bug."""

import uuid

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

pytestmark = pytest.mark.integration

_HASH = b"\x00" * 32
_PW = "argon2-hash-placeholder"


def _execute(engine: Engine, sql: str, **params: object) -> None:
    with engine.begin() as conn:
        conn.execute(text(sql), params)


def _demo_user(engine: Engine) -> uuid.UUID:
    user_id = uuid.uuid4()
    _execute(engine, "INSERT INTO users (id, role) VALUES (:id, 'demo_customer')", id=user_id)
    return user_id


def _thread(engine: Engine, owner_id: uuid.UUID) -> uuid.UUID:
    thread_id = uuid.uuid4()
    _execute(
        engine,
        "INSERT INTO threads (id, owner_id) VALUES (:id, :owner)",
        id=thread_id,
        owner=owner_id,
    )
    return thread_id


def _user_message(engine: Engine, thread_id: uuid.UUID, client_id: uuid.UUID | None) -> None:
    _execute(
        engine,
        "INSERT INTO messages (id, thread_id, role, content, client_message_id)"
        " VALUES (:id, :thread, 'user', 'hello', :client)",
        id=uuid.uuid4(),
        thread=thread_id,
        client=client_id,
    )


@pytest.mark.usefixtures("clean_database")
@pytest.mark.parametrize(
    ("sql", "constraint"),
    [
        ("INSERT INTO users (id, role) VALUES (:id, 'admin')", "ck_users_role_valid"),
        (
            "INSERT INTO users (id, role, email) VALUES (:id, 'operator', 'op@example.com')",
            "ck_users_operator_has_credentials",
        ),
        (
            "INSERT INTO users (id, role, email, password_hash)"
            " VALUES (:id, 'demo_customer', 'demo@example.com', :pw)",
            "ck_users_demo_customer_has_no_credentials",
        ),
        (
            "INSERT INTO users (id, role, email, password_hash)"
            " VALUES (:id, 'operator', 'Op@Example.com', :pw)",
            "ck_users_email_lowercase",
        ),
        (
            "INSERT INTO users (id, role, email, password_hash, backoffice_account_id,"
            " sandbox_scenario) VALUES (:id, 'operator', 'op@example.com', :pw, :id, 'x')",
            "ck_users_operator_has_no_sandbox",
        ),
        (
            "INSERT INTO users (id, role, backoffice_account_id)"
            " VALUES (:id, 'demo_customer', :id)",
            "ck_users_sandbox_fields_together",
        ),
        (
            "INSERT INTO users (id, role, sandbox_scenario)"
            " VALUES (:id, 'demo_customer', 'area_outage')",
            "ck_users_sandbox_fields_together",
        ),
        (
            "INSERT INTO users (id, role, backoffice_account_id, sandbox_scenario)"
            " VALUES (:id, 'demo_customer', :id, repeat('x', 65))",
            "ck_users_sandbox_scenario_length",
        ),
    ],
)
def test_user_constraints(db_engine: Engine, sql: str, constraint: str) -> None:
    with pytest.raises(IntegrityError, match=constraint):
        _execute(db_engine, sql, id=uuid.uuid4(), pw=_PW)


@pytest.mark.usefixtures("clean_database")
def test_operator_email_is_unique(db_engine: Engine) -> None:
    sql = (
        "INSERT INTO users (id, role, email, password_hash)"
        " VALUES (:id, 'operator', 'op@example.com', :pw)"
    )
    _execute(db_engine, sql, id=uuid.uuid4(), pw=_PW)
    with pytest.raises(IntegrityError, match="uq_users_email"):
        _execute(db_engine, sql, id=uuid.uuid4(), pw=_PW)


@pytest.mark.usefixtures("clean_database")
def test_a_sandbox_account_belongs_to_one_user(db_engine: Engine) -> None:
    sql = (
        "INSERT INTO users (id, role, backoffice_account_id, sandbox_scenario)"
        " VALUES (:id, 'demo_customer', :account, 'area_outage')"
    )
    account = uuid.uuid4()
    _execute(db_engine, sql, id=uuid.uuid4(), account=account)
    with pytest.raises(IntegrityError, match="uq_users_backoffice_account_id"):
        _execute(db_engine, sql, id=uuid.uuid4(), account=account)


@pytest.mark.usefixtures("clean_database")
def test_session_token_hash_must_be_32_bytes(db_engine: Engine) -> None:
    user_id = _demo_user(db_engine)
    with pytest.raises(IntegrityError, match="ck_sessions_token_hash_is_sha256"):
        _execute(
            db_engine,
            "INSERT INTO sessions (id, token_hash, user_id, expires_at)"
            " VALUES (:id, :hash, :user, now())",
            id=uuid.uuid4(),
            hash=b"short",
            user=user_id,
        )


@pytest.mark.usefixtures("clean_database")
def test_client_message_id_is_unique_per_thread(db_engine: Engine) -> None:
    user_id = _demo_user(db_engine)
    first, second = _thread(db_engine, user_id), _thread(db_engine, user_id)
    client_id = uuid.uuid4()
    _user_message(db_engine, first, client_id)
    with pytest.raises(IntegrityError, match="uq_messages_thread_id_client_message_id"):
        _user_message(db_engine, first, client_id)
    # The same client ID in a different thread is a different message.
    _user_message(db_engine, second, client_id)


@pytest.mark.usefixtures("clean_database")
def test_user_message_requires_client_id(db_engine: Engine) -> None:
    thread_id = _thread(db_engine, _demo_user(db_engine))
    with pytest.raises(IntegrityError, match="ck_messages_user_message_has_client_id"):
        _user_message(db_engine, thread_id, None)


@pytest.mark.usefixtures("clean_database")
def test_assistant_messages_without_client_id_do_not_collide(db_engine: Engine) -> None:
    thread_id = _thread(db_engine, _demo_user(db_engine))
    for _ in range(2):
        _execute(
            db_engine,
            "INSERT INTO messages (id, thread_id, role, content)"
            " VALUES (:id, :thread, 'assistant', 'reply')",
            id=uuid.uuid4(),
            thread=thread_id,
        )


@pytest.mark.usefixtures("clean_database")
def test_message_content_must_not_be_empty(db_engine: Engine) -> None:
    thread_id = _thread(db_engine, _demo_user(db_engine))
    with pytest.raises(IntegrityError, match="ck_messages_content_not_empty"):
        _execute(
            db_engine,
            "INSERT INTO messages (id, thread_id, role, content, client_message_id)"
            " VALUES (:id, :thread, 'user', '', :client)",
            id=uuid.uuid4(),
            thread=thread_id,
            client=uuid.uuid4(),
        )


@pytest.mark.usefixtures("clean_database")
def test_deleting_a_user_removes_their_data(db_engine: Engine) -> None:
    user_id = _demo_user(db_engine)
    thread_id = _thread(db_engine, user_id)
    _user_message(db_engine, thread_id, uuid.uuid4())
    _execute(
        db_engine,
        "INSERT INTO sessions (id, token_hash, user_id, expires_at) VALUES (:id, :h, :u, now())",
        id=uuid.uuid4(),
        h=_HASH,
        u=user_id,
    )
    _execute(db_engine, "DELETE FROM users WHERE id = :id", id=user_id)
    with db_engine.connect() as conn:
        for table in ("sessions", "threads", "messages"):
            assert conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0  # noqa: S608
