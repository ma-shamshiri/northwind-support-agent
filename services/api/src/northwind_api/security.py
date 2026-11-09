"""Session tokens and password hashing.

Session tokens are 32 random bytes (256 bits). Only their SHA-256 hash is stored, so a
leaked database contains no usable tokens. A fast hash is enough here: with 256 bits
of randomness a token cannot be guessed, so there is nothing to slow down. Passwords
are different: people choose guessable ones, so they get Argon2id, a deliberately slow,
memory-hard hash that makes guessing from a leaked hash expensive.
"""

import hashlib
import secrets
from functools import cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

# argon2-cffi's defaults: Argon2id, 64 MiB memory, 3 iterations, parallelism 4
# (RFC 9106's second recommended profile). About 55 ms per hash on a development
# laptop; callers in async code must run it in a worker thread.
_hasher = PasswordHasher()


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_session_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    """True if the hash used older parameters than the current defaults."""
    return _hasher.check_needs_rehash(password_hash)


@cache
def _dummy_hash() -> str:
    return _hasher.hash(secrets.token_urlsafe(16))


def burn_password_check(password: str) -> None:
    """Spends the same time as a real verification, for unknown accounts.

    Without it, a login for an unknown email would return measurably faster than
    one with a wrong password, revealing which emails have accounts.
    """
    verify_password(_dummy_hash(), password)
