"""Schema test for migration 0042: config_versions accepts the "company_profile" type (T-523).

Needed because config_type is VARCHAR with a CHECK (not a native enum), so saving the company
details' history fails unless the constraint lists the new value; and downgrading must delete those
rows first so the old constraint can be restored. Runs on a throwaway migrated PostgreSQL database
with synthetic rows.
"""

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

BACKEND_DIR = Path(__file__).resolve().parent.parent
INSERT_VERSION = text(
    "INSERT INTO config_versions "
    "(id, config_type, config_id, version_number, snapshot, created_at) "
    "VALUES (:id, :config_type, :config_id, 1, '{}'::jsonb, now())"
)


def alembic_config(url: str) -> Config:
    """An Alembic Config that targets the given database URL instead of DATABASE_URL."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


@pytest.fixture
def migration_0042_url(test_database_url: str) -> Iterator[str]:
    """Create a throwaway "<name>_m0042" database, yield its URL, then drop it."""
    shared_url = make_url(test_database_url)
    name = f"{shared_url.database}_m0042"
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


def test_upgrade_accepts_company_profile_and_downgrade_removes_those_rows(
    migration_0042_url: str,
) -> None:
    """After 0042 a company_profile version can be stored; 0041 deletes it and refuses new ones."""
    cfg = alembic_config(migration_0042_url)
    command.upgrade(cfg, "0041")
    engine = create_engine(migration_0042_url)
    try:
        # Before 0042 the CHECK refuses the new type.
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(
                INSERT_VERSION,
                {"id": uuid.uuid4(), "config_type": "company_profile", "config_id": uuid.uuid4()},
            )

        command.upgrade(cfg, "0042")
        with engine.begin() as conn:
            for config_type in ("company_profile", "voice"):
                conn.execute(
                    INSERT_VERSION,
                    {"id": uuid.uuid4(), "config_type": config_type, "config_id": uuid.uuid4()},
                )
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(
                INSERT_VERSION,
                {"id": uuid.uuid4(), "config_type": "unknown_type", "config_id": uuid.uuid4()},
            )

        command.downgrade(cfg, "0041")
        with engine.connect() as conn:
            remaining = dict(
                conn.execute(
                    text("SELECT config_type, count(*) FROM config_versions GROUP BY config_type")
                ).all()
            )
        # Migration 0021 also leaves an industry_profile row, so assert only what matters here.
        assert "company_profile" not in remaining
        assert remaining.get("voice") == 1
    finally:
        engine.dispose()
