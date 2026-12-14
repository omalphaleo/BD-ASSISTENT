"""Tests of the development reset command that empties every table except users (T-344).

Needed because the command deletes data: it must keep `users` and `alembic_version`, empty
everything else, refuse in production, and only ever act on the engine it is given (the tests use
the throwaway test database, never the development one). Data is synthetic.
"""

import pytest
from factories.core import make_user
from factories.leads import make_company
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

from app import reset_data
from app.core.models import User
from app.leads.models import Company


def test_tables_to_empty_keeps_users_and_alembic_history() -> None:
    """The pure filter: users and alembic_version are never listed; the rest is sorted."""
    names = ["people", "users", "alembic_version", "audit_log", "campaigns"]
    assert reset_data.tables_to_empty(names) == ["campaigns", "people"]


# Tables whose rows are inserted by a migration (not by tests) and that later tests on the shared
# test database rely on; the reset empties them, so the test below puts them back.
MIGRATION_SEEDED_TABLES = ("compliance_gate_status", "compliance_checklist_items")


def test_reset_empties_other_tables_but_keeps_users(migrated_engine: Engine) -> None:
    """After a reset the company is gone, the user survives and the migration history is intact."""
    # Kept in Python, not in helper tables: the reset empties every table, helpers included.
    seeds: dict[str, list[dict[str, object]]] = {}
    with migrated_engine.connect() as connection:
        for table in MIGRATION_SEEDED_TABLES:
            rows = connection.execute(text(f"SELECT * FROM {table}")).mappings()  # noqa: S608
            seeds[table] = [dict(row) for row in rows]
    try:
        _reset_and_check(migrated_engine)
    finally:
        # Put the seed rows back so the shared database is as the migrations left it.
        with migrated_engine.begin() as connection:
            for table, rows in seeds.items():
                for row in rows:
                    columns = ", ".join(row)
                    values = ", ".join(f":{column}" for column in row)
                    insert = f"INSERT INTO {table} ({columns}) VALUES ({values})"  # noqa: S608
                    connection.execute(text(insert), row)


def _reset_and_check(migrated_engine: Engine) -> None:
    """Run the reset on a company and a user, then assert what was emptied and what was kept."""
    with Session(migrated_engine) as session:
        user = make_user(session)
        make_company(session)
        session.commit()
        user_id = user.id

    emptied = reset_data.reset_tables(migrated_engine)

    assert "companies" in emptied
    # audit_log is append-only (its trigger refuses TRUNCATE), so a reset must leave it alone.
    assert not {"users", "alembic_version", "audit_log"} & set(emptied)
    with Session(migrated_engine) as session:
        assert session.scalar(select(func.count()).select_from(Company)) == 0
        assert session.get(User, user_id) is not None
        versions = session.execute(text("SELECT count(*) FROM alembic_version")).scalar_one()
        assert versions >= 1
        session.delete(session.get(User, user_id))  # leave the test database as it was found
        session.commit()


def test_a_reset_in_production_is_refused_before_touching_the_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """APP_ENV=production: main() returns 1, prints why and never asks for an engine."""

    class ProductionSettings:
        app_env = reset_data.PRODUCTION_ENV

    def fail_if_called() -> Engine:
        raise AssertionError("the database must not be opened in production")

    monkeypatch.setattr(reset_data, "get_settings", lambda: ProductionSettings())
    monkeypatch.setattr(reset_data, "get_engine", fail_if_called)

    assert reset_data.main(["--yes"]) == 1
    assert "production" in capsys.readouterr().out
