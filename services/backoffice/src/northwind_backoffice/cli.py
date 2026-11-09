"""Backoffice admin command line.

    uv run northwind-backoffice create-database
    uv run northwind-backoffice export-openapi

`create-database` creates the database named in BACKOFFICE_DATABASE_URL if it does not
exist yet. The Postgres image runs its init scripts only on a fresh volume, so a
database added after the volume was created (as this one was) needs an explicit step.
The command is safe to repeat. Connection details and passwords are never printed.

`export-openapi` writes the contract snapshot, services/backoffice/openapi.json (see
contract.py). It needs no configuration and opens no connection.
"""

import argparse
import sys

from pydantic import ValidationError
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.exc import SQLAlchemyError

from northwind_backoffice.config import DatabaseSettings


def create_database(database_url: str) -> bool:
    """Creates the database if missing. Returns True if it was created."""
    url = make_url(database_url)
    name = url.database or ""
    # CREATE DATABASE cannot run in a transaction (hence AUTOCOMMIT) and needs a
    # connection to another database (hence the maintenance database `postgres`).
    admin = create_engine(
        url.set(database="postgres"), isolation_level="AUTOCOMMIT", hide_parameters=True
    )
    try:
        with admin.connect() as conn:
            exists = conn.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": name}
            )
            if exists:
                return False
            quoted = conn.dialect.identifier_preparer.quote(name)
            conn.execute(text(f"CREATE DATABASE {quoted}"))
            return True
    finally:
        admin.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="northwind-backoffice", description="Backoffice admin commands."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "create-database", help="create the database in BACKOFFICE_DATABASE_URL if missing"
    )
    commands.add_parser("export-openapi", help="write services/backoffice/openapi.json")
    args = parser.parse_args(argv)

    if args.command == "export-openapi":
        # Imported here: building the app is not needed for create-database.
        from northwind_backoffice import contract

        contract.SNAPSHOT.write_text(contract.render(contract.openapi()))
        sys.stdout.write(f"Wrote {contract.SNAPSHOT.name}.\n")
        return 0

    try:
        settings = DatabaseSettings()
    except ValidationError as exc:
        # Inputs are hidden in these errors (hide_input_in_errors).
        sys.stderr.write(f"Invalid configuration:\n{exc}\n")
        return 2
    url = settings.database_url.get_secret_value()
    name = make_url(url).database
    if not name:
        sys.stderr.write("BACKOFFICE_DATABASE_URL names no database.\n")
        return 2
    try:
        created = create_database(url)
    except SQLAlchemyError as exc:
        # The exception type only: driver messages can include connection details.
        sys.stderr.write(f"Could not create database {name}: {type(exc).__name__}.\n")
        return 1
    sys.stdout.write(
        f"Created database {name}.\n" if created else f"Database {name} already exists.\n"
    )
    return 0
