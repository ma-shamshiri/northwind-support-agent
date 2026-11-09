"""Admin command line. Operator accounts are created only here; the API has no signup.

    uv run northwind-api create-operator

reads OPERATOR_EMAIL, OPERATOR_PASSWORD and DATABASE_URL from the environment or
`.env`. The password is never printed.
"""

import argparse
import asyncio
import sys

from pydantic import SecretStr, ValidationError, field_validator
from sqlalchemy.exc import IntegrityError

from northwind_api.config import DatabaseSettings
from northwind_api.db import create_engine, create_session_factory
from northwind_api.security import hash_password
from northwind_api.sessions import create_operator, normalize_email

MIN_PASSWORD_LENGTH = 12


class OperatorSettings(DatabaseSettings):
    operator_email: str
    operator_password: SecretStr

    @field_validator("operator_email")
    @classmethod
    def _plausible_email(cls, value: str) -> str:
        value = normalize_email(value)
        local, _, domain = value.partition("@")
        if not local or "." not in domain:
            raise ValueError("must be an email address")
        return value

    @field_validator("operator_password")
    @classmethod
    def _long_enough(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < MIN_PASSWORD_LENGTH:
            raise ValueError(f"must be at least {MIN_PASSWORD_LENGTH} characters")
        return value


async def _create_operator(settings: OperatorSettings) -> int:
    engine = create_engine(settings.database_url)
    try:
        password_hash = await asyncio.to_thread(
            hash_password, settings.operator_password.get_secret_value()
        )
        async with create_session_factory(engine)() as db:
            try:
                await create_operator(db, settings.operator_email, password_hash)
            except IntegrityError:
                sys.stderr.write(f"An account for {settings.operator_email} already exists.\n")
                return 1
    finally:
        await engine.dispose()
    sys.stdout.write(f"Created operator {settings.operator_email}.\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="northwind-api", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "create-operator",
        help="create an operator account from OPERATOR_EMAIL and OPERATOR_PASSWORD",
    )
    parser.parse_args(argv)

    try:
        settings = OperatorSettings()
    except ValidationError as exc:
        # Inputs are hidden in these errors (hide_input_in_errors), so this never
        # prints the password.
        sys.stderr.write(f"Invalid configuration:\n{exc}\n")
        return 2
    return asyncio.run(_create_operator(settings))
