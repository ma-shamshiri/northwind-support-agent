"""Admin command line. Operator accounts are created only here; the API has no signup.

    uv run northwind-api create-operator

reads OPERATOR_EMAIL, OPERATOR_PASSWORD and DATABASE_URL from the environment or
`.env`. The password is never printed. With --replace-password, an existing operator
gets the new password and their open sessions are revoked (the end-to-end test uses
this for its own throwaway operator).

    uv run northwind-api setup-checkpoints

creates or migrates the agent's checkpoint tables (schema agent_checkpoints) in the
DATABASE_URL database. A deployment step after `alembic upgrade head`; safe to repeat.

    uv run northwind-api expire-action-requests

expires every action request whose confirmation or approval deadline has passed and
tells each customer in their thread. Requests also expire lazily when read or
decided, and the worker expires the rest every minute (northwind_worker.jobs); this
command does the same at once. Safe to repeat.

    uv run northwind-api spending status|pause|resume

the daily spending kill switch (northwind_api.limits): shows today's spending, or
stops and restarts every model call of every API process at once.

    uv run northwind-api agent-eval prepare | estimate | run | report | compare

the agent evaluation (milestone C, northwind_api.evaluation): `run` calls a real model
and is paid, so it runs only with approval. It replaces the M5 `agent-smoke` runner,
whose recorded results stay in results/agent-smoke/.
"""

import argparse
import asyncio
import sys

from pydantic import SecretStr, ValidationError, field_validator
from redis.asyncio import Redis
from sqlalchemy.exc import IntegrityError

from agent_core.checkpoints import SCHEMA, setup_checkpoints
from northwind_api import actions
from northwind_api.config import DatabaseSettings, Settings
from northwind_api.db import create_engine, create_session_factory
from northwind_api.evaluation import cli as evaluation_cli
from northwind_api.limits import Limits, limit_settings
from northwind_api.security import hash_password
from northwind_api.sessions import create_operator, normalize_email, replace_operator_password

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


async def _create_operator(settings: OperatorSettings, replace: bool) -> int:
    engine = create_engine(settings.database_url)
    try:
        password_hash = await asyncio.to_thread(
            hash_password, settings.operator_password.get_secret_value()
        )
        async with create_session_factory(engine)() as db:
            if replace and await replace_operator_password(
                db, settings.operator_email, password_hash
            ):
                sys.stdout.write(f"Replaced the password of operator {settings.operator_email}.\n")
                return 0
            try:
                await create_operator(db, settings.operator_email, password_hash)
            except IntegrityError:
                sys.stderr.write(f"An account for {settings.operator_email} already exists.\n")
                return 1
    finally:
        await engine.dispose()
    sys.stdout.write(f"Created operator {settings.operator_email}.\n")
    return 0


def _setup_checkpoints() -> int:
    try:
        settings = DatabaseSettings()
    except ValidationError as exc:
        sys.stderr.write(f"Invalid configuration:\n{exc}\n")
        return 2
    asyncio.run(setup_checkpoints(settings.database_url.get_secret_value()))
    sys.stdout.write(f"Checkpoint tables ready in schema {SCHEMA}.\n")
    return 0


async def _expire(settings: DatabaseSettings) -> int:
    engine = create_engine(settings.database_url)
    try:
        async with create_session_factory(engine)() as db:
            expired = await actions.expire_overdue(db)
            await db.commit()
    finally:
        await engine.dispose()
    sys.stdout.write(f"Expired {len(expired)} action requests.\n")
    return 0


def _expire_action_requests() -> int:
    try:
        settings = DatabaseSettings()
    except ValidationError as exc:
        sys.stderr.write(f"Invalid configuration:\n{exc}\n")
        return 2
    return asyncio.run(_expire(settings))


async def _spending(settings: Settings, action: str) -> int:
    redis = Redis.from_url(settings.redis_url.get_secret_value())
    try:
        limits = Limits(redis, limit_settings(settings))
        if action == "pause":
            await limits.pause()
        elif action == "resume":
            await limits.resume()
        paused, spent, limit = await limits.status()
    finally:
        await redis.aclose()
    state = "paused" if paused else "running"
    sys.stdout.write(f"Spending {state}: ${spent:.4f} of ${limit:.2f} today (UTC).\n")
    return 0


def _spending_command(action: str) -> int:
    try:
        settings = Settings()
    except ValidationError as exc:
        sys.stderr.write(f"Invalid configuration:\n{exc}\n")
        return 2
    return asyncio.run(_spending(settings, action))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="northwind-api", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser(
        "create-operator",
        help="create an operator account from OPERATOR_EMAIL and OPERATOR_PASSWORD",
    )
    create.add_argument(
        "--replace-password",
        action="store_true",
        help="if the operator exists, set this password and revoke their sessions",
    )
    commands.add_parser(
        "setup-checkpoints",
        help="create or migrate the agent's checkpoint tables (after alembic upgrade head)",
    )
    commands.add_parser(
        "expire-action-requests",
        help="expire action requests past their deadline and tell the customers",
    )
    spending = commands.add_parser(
        "spending",
        help="pause or resume all model calls (the kill switch), or show today's spending",
    )
    spending.add_argument("action", choices=["status", "pause", "resume"])
    evaluation_cli.add_parser(commands)
    args = parser.parse_args(argv)
    if args.command == "spending":
        return _spending_command(args.action)
    if args.command == "setup-checkpoints":
        return _setup_checkpoints()
    if args.command == "expire-action-requests":
        return _expire_action_requests()
    if args.command == "agent-eval":
        return evaluation_cli.handle(args)

    try:
        settings = OperatorSettings()
    except ValidationError as exc:
        # Inputs are hidden in these errors (hide_input_in_errors), so this never
        # prints the password.
        sys.stderr.write(f"Invalid configuration:\n{exc}\n")
        return 2
    return asyncio.run(_create_operator(settings, args.replace_password))
