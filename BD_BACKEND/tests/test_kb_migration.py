"""Test that migration 0017 (knowledge item embedding-failure columns) round-trips cleanly (M4-A1).

Needed because the shared test database is only ever upgraded, so a broken downgrade() would go
unnoticed; this runs the round trip on its own throwaway database, and checks the two columns are
nullable and that existing rows keep NULL in both (nothing is backfilled).
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

BACKEND_DIR = Path(__file__).resolve().parent.parent
NEW_COLUMNS = ("embedding_failed_at", "embedding_error_class")


def _alembic_config(url: str) -> Config:
    """Build an Alembic Config that targets the given database URL instead of DATABASE_URL."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def _columns(url: str) -> dict[str, str]:
    """Return {column: is_nullable} for the two new columns of knowledge_items."""
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT column_name, is_nullable FROM information_schema.columns"
                    " WHERE table_name = 'knowledge_items' AND column_name = ANY(:names)"
                ),
                {"names": list(NEW_COLUMNS)},
            )
            return {name: nullable for name, nullable in rows}
    finally:
        engine.dispose()


@pytest.fixture
def roundtrip_url(test_database_url: str) -> Iterator[str]:
    """Create an empty "<name>_kb_columns" database, yield its URL, then drop it."""
    shared_url = make_url(test_database_url)
    name = f"{shared_url.database}_kb_columns"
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


def test_0017_adds_two_nullable_columns_and_downgrade_removes_them(roundtrip_url: str) -> None:
    """Head has both columns (nullable); downgrade to 0016 drops them; re-upgrade restores them."""
    cfg = _alembic_config(roundtrip_url)

    command.upgrade(cfg, "head")
    assert _columns(roundtrip_url) == {"embedding_failed_at": "YES", "embedding_error_class": "YES"}

    command.downgrade(cfg, "0016")
    assert _columns(roundtrip_url) == {}

    command.upgrade(cfg, "head")
    assert len(_columns(roundtrip_url)) == 2


def test_0017_leaves_existing_items_with_null_failure_columns(roundtrip_url: str) -> None:
    """An item stored before 0017 has NULL in both columns after upgrading (no backfill)."""
    cfg = _alembic_config(roundtrip_url)
    command.upgrade(cfg, "0016")
    engine = create_engine(roundtrip_url)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO knowledge_items (type, title, body, content_hash, created_at,"
                    " updated_at) VALUES ('solution', 't', 'b', :hash, now(), now())"
                ),
                {"hash": "a" * 64},
            )
    finally:
        engine.dispose()

    command.upgrade(cfg, "head")

    engine = create_engine(roundtrip_url)
    try:
        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT embedding_failed_at, embedding_error_class FROM knowledge_items")
            ).one()
    finally:
        engine.dispose()
    assert tuple(row) == (None, None)
