"""Development reset: empties every table except `users`, `alembic_version` and `audit_log`.

Needed so a developer can clear imported leads, campaigns, queues and settings and start a test
run from scratch without losing the sign-in accounts. Run it from BD_BACKEND/ with
`python -m app.reset_data` (in Docker: `bash scripts/reset-data.sh`, which wraps the same command).
It lists the tables from the database itself, so a table added by a later migration is covered
without editing this file. It never runs when APP_ENV is "production".

`alembic_version` is also kept: it records which migrations ran, and emptying it would make the
next `alembic upgrade head` try to create every table again. `audit_log` is kept because it is
append-only (its trigger blocks TRUNCATE).
"""

import argparse
import sys
from collections.abc import Iterable

from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.config import PRODUCTION_ENV, get_settings
from app.content.seed_defaults import seed_defaults
from app.db import get_engine
from app.leads.seed_reference_data import seed_reference_data

# Tables that are never emptied: the accounts the developer signs in with, Alembic's history, and
# the audit log. The audit log is append-only by design: a database trigger refuses TRUNCATE, and
# bypassing it would defeat the record that sensitive actions were logged. Its rows only hold ids
# and counts, so keeping them after a reset does no harm.
KEPT_TABLES = frozenset({"users", "alembic_version", "audit_log"})
CONFIRMATION_WORD = "reset"
SCHEMA = "public"


class ProductionResetRefusedError(Exception):
    """The environment is production, so emptying the database is never allowed."""


def tables_to_empty(all_tables: Iterable[str]) -> list[str]:
    """The tables a reset empties: every table except the kept ones, sorted for stable output."""
    return sorted(table for table in all_tables if table not in KEPT_TABLES)


def list_tables(engine: Engine) -> list[str]:
    """Every ordinary table in the `public` schema (views and other schemas are ignored)."""
    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = :schema"),
            {"schema": SCHEMA},
        )
        return [row[0] for row in rows]


def reset_tables(engine: Engine) -> list[str]:
    """Empty every table except the kept ones in one transaction and return their names.

    One TRUNCATE statement names all the tables, so foreign keys between them do not block it.
    `CASCADE` is deliberately not used: it would also empty `users` if a kept table were ever
    referenced by an emptied one; PostgreSQL refuses instead and nothing is changed.
    `RESTART IDENTITY` resets any auto-number counters.

    Raises:
        sqlalchemy.exc.DBAPIError: PostgreSQL refused the statement; the transaction is rolled
            back, so no table is half-emptied.
    """
    tables = tables_to_empty(list_tables(engine))
    if not tables:
        return []
    quote = engine.dialect.identifier_preparer.quote
    names = ", ".join(f"{quote(SCHEMA)}.{quote(table)}" for table in tables)
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE TABLE {names} RESTART IDENTITY"))
    return tables


def reseed_defaults(engine: Engine) -> None:
    """Put back the default voice, profiles, structures and industry and state mappings.

    A reset also empties these, and the drafting engine cannot work without them.
    """
    with Session(engine) as session:
        seed_defaults(session)
        seed_reference_data(session)
        session.commit()


def parse_args(argv: list[str]) -> argparse.Namespace:
    """Read the command line: `--yes` skips the question, `--reseed` restores default content."""
    parser = argparse.ArgumentParser(description="Empty every table except users.")
    parser.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    parser.add_argument(
        "--reseed",
        action="store_true",
        help="afterwards, restore the default voice, profiles, structures and mappings",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Ask for confirmation, empty the tables and print what was done.

    Returns:
        0 on success, 1 when refused (production) or cancelled.
    """
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if get_settings().app_env == PRODUCTION_ENV:
        print("Refused: APP_ENV is production. This command only runs in development.")
        return 1
    engine = get_engine()
    database = make_url(get_settings().database_url).database
    tables = tables_to_empty(list_tables(engine))
    print(f"Database: {database}")
    print(
        f"This will delete ALL rows of {len(tables)} tables. "
        "Kept: users, alembic_version, audit_log."
    )
    if not args.yes:
        answer = input(f'Type "{CONFIRMATION_WORD}" to continue: ').strip().lower()
        if answer != CONFIRMATION_WORD:
            print("Cancelled. Nothing was changed.")
            return 1
    emptied = reset_tables(engine)
    print(f"Emptied {len(emptied)} tables. Users were kept.")
    if args.reseed:
        reseed_defaults(engine)
        print("Restored the default content and mappings.")
    else:
        print(
            "Default voice, profiles, structures and mappings are gone too; run again with "
            "--reseed (or the two seed commands) before drafting."
        )
    print("Everyone is signed out: the sessions table was emptied, so sign in again.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
