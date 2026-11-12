"""Idempotent writes: a retried request never repeats its side effect.

Every agent write carries an `Idempotency-Key` header, chosen by the caller and reused
on retry. Keys are scoped per account and endpoint and kept for at least 7 days, long
enough to cover a human approval that waits hours before the write is (re)sent.

One transaction per write, in this order:

1. Lock the account row (`FOR NO KEY UPDATE`). All writes for one account run one
   at a time, so limits such as the rolling credit total cannot be raced past. This
   lock mode does not conflict with the `KEY SHARE` locks that foreign-key inserts
   take on the account, so writes cannot deadlock on it.
2. Claim the key: `INSERT ... ON CONFLICT DO NOTHING` into idempotency_keys, with a
   hash of the request. This is the milestone 2 pattern: a unique key, and an insert
   that does nothing if the key exists.
3. If claimed: check the business rules, perform the side effect, store the response
   on the key row, and commit. Claim, side effect and stored response commit together
   or not at all, so a committed key always has its response. A rule rejection rolls
   everything back, including the claim: nothing happened, so the key stays free and
   a retry is evaluated afresh. (Callers must therefore not retry a 4xx blindly.)
4. If not claimed, the key was used before: same request hash, return the stored
   response unchanged; different hash, 409.

When two identical requests race, the second waits on the account lock (and, without
it, would wait on the first transaction's uncommitted key row, as in milestone 2).
When the first commits, the second finds the committed key and returns the stored
response: one side effect, the same response twice.
"""

import hashlib
import json
import re
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Any

from fastapi import Header
from pydantic import BaseModel
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from northwind_backoffice.errors import ApiError
from northwind_backoffice.models import Account, IdempotencyKey

HEADER = "Idempotency-Key"
REPLAYED_HEADER = "Idempotent-Replayed"
# Printable ASCII without spaces, 1-255 characters. A UUID is recommended.
_VALID_KEY = re.compile(r"[\x21-\x7e]{1,255}")


async def require_idempotency_key(
    idempotency_key: Annotated[
        str | None,
        Header(
            alias=HEADER,
            description="Unique per logical write; reuse it when retrying. A UUID is recommended.",
        ),
    ] = None,
) -> str:
    """Dependency: the request's Idempotency-Key, or 400."""
    if idempotency_key is None:
        raise ApiError(400, "idempotency_key_missing", f"The {HEADER} header is required.")
    if not _VALID_KEY.fullmatch(idempotency_key):
        raise ApiError(
            400,
            "idempotency_key_invalid",
            f"{HEADER} must be 1-255 printable ASCII characters without spaces.",
        )
    return idempotency_key


def request_hash(endpoint: str, path_params: Mapping[str, str], body: BaseModel | None) -> bytes:
    """SHA-256 over a canonical form of the request.

    The body is hashed after validation (`model_dump`), so key order, whitespace and
    omitted fields that take their default do not change the hash; any change of
    meaning (another amount, another appointment in the path) does.
    """
    canonical = json.dumps(
        {
            "endpoint": endpoint,
            "path": dict(path_params),
            "body": body.model_dump(mode="json") if body is not None else {},
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode()).digest()


@dataclass(frozen=True)
class WriteResult:
    status_code: int
    body: dict[str, Any]
    replayed: bool


Action = Callable[[Account], Awaitable[tuple[int, BaseModel]]]


async def lock_account(db: AsyncSession, account_id: uuid.UUID) -> Account:
    account: Account | None = await db.scalar(
        select(Account)
        .where(Account.id == account_id)
        .with_for_update(key_share=True)  # FOR NO KEY UPDATE
        # Re-read the row under the lock even if this session loaded it before.
        .execution_options(populate_existing=True)
    )
    if account is None:
        raise ApiError(404, "account_not_found", "No account with this ID.")
    return account


async def run_idempotent(
    db: AsyncSession,
    *,
    account_id: uuid.UUID,
    endpoint: str,
    key: str,
    fingerprint: bytes,
    action: Action,
    after_commit: Callable[[], Awaitable[None]] | None = None,
) -> WriteResult:
    """Runs `action` at most once per (account, endpoint, key); see the module doc.

    `after_commit` runs only after a new write has committed; fault injection uses
    it for commit_then_fail. A replay never calls it: nothing new was committed.
    """
    try:
        account = await lock_account(db, account_id)
        claimed = await db.scalar(
            insert(IdempotencyKey)
            .values(account_id=account_id, endpoint=endpoint, key=key, request_hash=fingerprint)
            .on_conflict_do_nothing(
                index_elements=[
                    IdempotencyKey.account_id,
                    IdempotencyKey.endpoint,
                    IdempotencyKey.key,
                ]
            )
            .returning(IdempotencyKey.key)
        )
        if claimed is None:
            return await _replay(db, account_id, endpoint, key, fingerprint)

        status_code, response = await action(account)
        body = response.model_dump(mode="json")
        await db.execute(
            update(IdempotencyKey)
            .where(
                IdempotencyKey.account_id == account_id,
                IdempotencyKey.endpoint == endpoint,
                IdempotencyKey.key == key,
            )
            .values(response_status=status_code, response_body=body)
        )
        await db.commit()
    except Exception:
        # Business-rule rejections and unexpected errors alike: undo the claim and
        # any partial side effect, and release the account lock at once. (On
        # cancellation, closing the session rolls back instead.)
        await db.rollback()
        raise
    if after_commit is not None:
        await after_commit()
    return WriteResult(status_code=status_code, body=body, replayed=False)


async def _replay(
    db: AsyncSession, account_id: uuid.UUID, endpoint: str, key: str, fingerprint: bytes
) -> WriteResult:
    stored = (
        await db.execute(
            select(
                IdempotencyKey.request_hash,
                IdempotencyKey.response_status,
                IdempotencyKey.response_body,
            ).where(
                IdempotencyKey.account_id == account_id,
                IdempotencyKey.endpoint == endpoint,
                IdempotencyKey.key == key,
            )
        )
    ).one()
    await db.rollback()  # nothing to write; releases the account lock
    if stored.request_hash != fingerprint:
        raise ApiError(
            409,
            "idempotency_key_reused",
            f"This {HEADER} was already used for a different request.",
        )
    if stored.response_status is None or stored.response_body is None:
        # Impossible while claim and response commit together; fail loudly if not.
        raise RuntimeError("committed idempotency key without a stored response")
    return WriteResult(status_code=stored.response_status, body=stored.response_body, replayed=True)


# The contract (ADR 0002) promises at least this long; an approval may wait a weekend.
MIN_RETENTION_DAYS = 7


async def purge_expired_keys(db: AsyncSession, retention_days: int) -> int:
    """Deletes keys older than `retention_days`; returns how many. A key that old
    protects nothing the contract promises: callers retry within minutes, and an
    approved write is resent within the 24-hour approval window."""
    if retention_days < MIN_RETENTION_DAYS:
        raise ValueError(f"keys are kept at least {MIN_RETENTION_DAYS} days")
    result = await db.execute(
        delete(IdempotencyKey).where(
            IdempotencyKey.created_at < func.now() - timedelta(days=retention_days)
        )
    )
    await db.commit()
    return int(getattr(result, "rowcount", 0) or 0)
