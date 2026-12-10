"""Tests for migration 0034 (email_sequences.approval_request_note, T-247).

Needed because the rep's optional note for the admin lives in a new column: it must exist, stay
nullable, refuse more than 500 characters at the database level, and be removed by the
downgrade. The downgrade test runs on a throwaway database so the shared test database is never
downgraded; the constraint test uses the shared, fully migrated database. All data is synthetic.
"""

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import IntegrityError

BACKEND_DIR = Path(__file__).resolve().parent.parent
CONSTRAINT = "ck_email_sequences_approval_request_note_length"


def alembic_config(url: str) -> Config:
    """An Alembic Config that targets the given database URL instead of DATABASE_URL."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


@pytest.fixture
def migration_0034_url(test_database_url: str) -> Iterator[str]:
    """Create a throwaway "<name>_m0034" database, yield its URL, then drop it."""
    shared_url = make_url(test_database_url)
    name = f"{shared_url.database}_m0034"
    drop_sql = text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    admin = create_engine(shared_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(drop_sql)
            conn.execute(text(f'CREATE DATABASE "{name}"'))
        yield shared_url.set(database=name).render_as_string(hide_password=False)
    finally:
        with admin.connect() as conn:
            conn.execute(drop_sql)
        admin.dispose()


def test_upgrade_adds_the_column_and_downgrade_removes_it(migration_0034_url: str) -> None:
    """Upgrade to 0034 adds the nullable column and the CHECK; downgrade to 0033 removes both."""
    cfg = alembic_config(migration_0034_url)
    command.upgrade(cfg, "0034")
    engine = create_engine(migration_0034_url)
    try:
        inspector = inspect(engine)
        columns = {c["name"]: c for c in inspector.get_columns("email_sequences")}
        assert columns["approval_request_note"]["nullable"] is True
        checks = {c["name"] for c in inspector.get_check_constraints("email_sequences")}
        assert CONSTRAINT in checks

        command.downgrade(cfg, "0033")
        inspector = inspect(engine)
        assert "approval_request_note" not in {
            c["name"] for c in inspector.get_columns("email_sequences")
        }
        assert CONSTRAINT not in {
            c["name"] for c in inspector.get_check_constraints("email_sequences")
        }
    finally:
        engine.dispose()


def test_check_allows_null_and_500_characters_but_not_501(migrated_engine: Engine) -> None:
    """NULL and a 500-character note are stored; a 501-character note is refused."""
    with migrated_engine.connect() as conn:
        outer = conn.begin()
        try:
            cases = ((None, True), ("x" * 500, True), ("x" * 501, False))
            for value, allowed in cases:
                savepoint = conn.begin_nested()
                try:
                    conn.execute(text("SET session_replication_role = replica"))
                    conn.execute(
                        text(
                            "INSERT INTO email_sequences (id, campaign_lead_id, status, "
                            "approval_request_note, created_at, updated_at) "
                            "VALUES (:id, :lead, 'ready', :note, now(), now())"
                        ),
                        {"id": uuid.uuid4(), "lead": uuid.uuid4(), "note": value},
                    )
                    savepoint.commit()
                    assert allowed, "a 501-character note should have been refused"
                except IntegrityError:
                    savepoint.rollback()
                    assert not allowed, "a note of this length should have been accepted"
        finally:
            outer.rollback()
