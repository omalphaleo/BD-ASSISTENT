"""Test that migration 0018 (guidance columns on email_sequences) round-trips cleanly (M4-B3).

Needed because the shared test database is only ever upgraded, so a broken downgrade() in
0018_sequence_guidance would go unnoticed; this runs the round trip on its own throwaway
database and checks both new columns are nullable JSONB that the model matches.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

BACKEND_DIR = Path(__file__).resolve().parent.parent
NEW_COLUMNS = ("guidance", "knowledge_item_ids")


def _alembic_config(url: str) -> Config:
    """Build an Alembic Config that targets the given database URL instead of DATABASE_URL."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def _columns(url: str) -> dict[str, tuple[str, str]]:
    """Return {column: (data_type, is_nullable)} of the new columns that exist on the table."""
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                    "WHERE table_name = 'email_sequences' AND column_name = ANY(:names)"
                ),
                {"names": list(NEW_COLUMNS)},
            ).all()
    finally:
        engine.dispose()
    return {name: (data_type, nullable) for name, data_type, nullable in rows}


@pytest.fixture
def roundtrip_url(test_database_url: str) -> Iterator[str]:
    """Create an empty "<name>_sequence_guidance" database, yield its URL, then drop it."""
    # Separate throwaway database: a downgrade on the shared _test database would break
    # the other tests.
    shared_url = make_url(test_database_url)
    name = f"{shared_url.database}_sequence_guidance"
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


def test_guidance_migration_upgrades_and_downgrades(roundtrip_url: str) -> None:
    """Head has both nullable JSONB columns; downgrade to 0017 removes them; upgrade restores."""
    cfg = _alembic_config(roundtrip_url)

    command.upgrade(cfg, "head")
    assert _columns(roundtrip_url) == {name: ("jsonb", "YES") for name in NEW_COLUMNS}

    command.downgrade(cfg, "0017")
    assert _columns(roundtrip_url) == {}

    command.upgrade(cfg, "head")
    assert set(_columns(roundtrip_url)) == set(NEW_COLUMNS)
