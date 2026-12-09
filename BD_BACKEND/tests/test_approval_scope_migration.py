"""Tests for migration 0031 (email_sequences.approval_request_scope, T-235).

Needed because the scope tells a whole-campaign request from single-lead requests: the column
must exist and stay nullable, only 'campaign' and 'lead' may be stored, leads already waiting must
be backfilled to 'lead', and the downgrade must remove the column again. The backfill test runs on
a throwaway database so downgrading never alters the shared test database; the constraint test
uses the shared, fully migrated database. All data is synthetic.
"""

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Connection, Engine, make_url
from sqlalchemy.exc import IntegrityError

BACKEND_DIR = Path(__file__).resolve().parent.parent
CONSTRAINT = "ck_email_sequences_approval_request_scope_valid"


def alembic_config(url: str) -> Config:
    """An Alembic Config that targets the given database URL instead of DATABASE_URL."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


@pytest.fixture
def migration_0031_url(test_database_url: str) -> Iterator[str]:
    """Create a throwaway "<name>_m0031" database, yield its URL, then drop it."""
    shared_url = make_url(test_database_url)
    name = f"{shared_url.database}_m0031"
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


def _insert_sequence(conn: Connection, status: str) -> uuid.UUID:
    """Insert one bare sequence row at revision 0030 (foreign keys are switched off for the row).

    The scope backfill only reads email_sequences.status, so the campaign, lead and person rows a
    real sequence needs are not created; `session_replication_role = replica` skips the FK checks.
    """
    sequence_id = uuid.uuid4()
    conn.execute(text("SET session_replication_role = replica"))
    conn.execute(
        text(
            "INSERT INTO email_sequences (id, campaign_lead_id, status, created_at, updated_at) "
            "VALUES (:id, :lead, :status, now(), now())"
        ),
        {"id": sequence_id, "lead": uuid.uuid4(), "status": status},
    )
    return sequence_id


def test_upgrade_backfills_waiting_leads_and_downgrade_drops_the_column(
    migration_0031_url: str,
) -> None:
    """Waiting leads become 'lead', other leads stay NULL, and downgrade removes the column."""
    cfg = alembic_config(migration_0031_url)
    command.upgrade(cfg, "0030")
    engine = create_engine(migration_0031_url)
    try:
        with engine.begin() as conn:
            waiting = _insert_sequence(conn, "waiting_for_approval")
            ready = _insert_sequence(conn, "ready")
            approved = _insert_sequence(conn, "approved")

        command.upgrade(cfg, "0031")

        with engine.connect() as conn:
            rows = dict(
                conn.execute(
                    text("SELECT id, approval_request_scope FROM email_sequences")
                ).all()
            )
        assert rows[waiting] == "lead"
        assert rows[ready] is None
        assert rows[approved] is None

        command.downgrade(cfg, "0030")
        columns = {c["name"] for c in inspect(engine).get_columns("email_sequences")}
        assert "approval_request_scope" not in columns
    finally:
        engine.dispose()


def test_column_is_nullable_text_and_check_limits_the_values(migrated_engine: Engine) -> None:
    """The head schema has a nullable column; 'campaign', 'lead' and NULL pass, 'other' fails."""
    columns = {c["name"]: c for c in inspect(migrated_engine).get_columns("email_sequences")}
    assert columns["approval_request_scope"]["nullable"] is True
    checks = {c["name"] for c in inspect(migrated_engine).get_check_constraints("email_sequences")}
    assert CONSTRAINT in checks

    with migrated_engine.connect() as conn:
        outer = conn.begin()
        try:
            cases = (("campaign", True), ("lead", True), (None, True), ("other", False))
            for value, allowed in cases:
                savepoint = conn.begin_nested()
                try:
                    conn.execute(text("SET session_replication_role = replica"))
                    conn.execute(
                        text(
                            "INSERT INTO email_sequences (id, campaign_lead_id, status, "
                            "approval_request_scope, created_at, updated_at) "
                            "VALUES (:id, :lead, 'ready', :scope, now(), now())"
                        ),
                        {"id": uuid.uuid4(), "lead": uuid.uuid4(), "scope": value},
                    )
                    savepoint.commit()
                    assert allowed, f"{value!r} should have been refused"
                except IntegrityError:
                    savepoint.rollback()
                    assert not allowed, f"{value!r} should have been accepted"
        finally:
            outer.rollback()
