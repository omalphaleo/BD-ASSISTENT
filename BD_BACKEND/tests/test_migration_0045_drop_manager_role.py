"""Tests for migration 0045 (removing the manager value from the user_role enum, T-600).

Needed because the migration rewrites live data and a Postgres enum: existing managers must
become reps and the enum must end up as (rep, admin). It runs on its own throwaway database so
downgrading to 0044 and upgrading again never alters the shared test database.
"""

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _alembic_config(url: str) -> Config:
    """Build an Alembic Config that targets the given database URL instead of DATABASE_URL."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    # A bare % would be treated as ConfigParser interpolation, so it is doubled.
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


@pytest.fixture
def migration_0045_url(test_database_url: str) -> Iterator[str]:
    """Create a throwaway "<name>_m0045" database, yield its URL, then drop it."""
    shared_url = make_url(test_database_url)
    name = f"{shared_url.database}_m0045"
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


def _insert_user(url: str, email: str, role: str) -> uuid.UUID:
    """Insert one user with the given role through raw SQL (the ORM enum no longer has manager)."""
    user_id = uuid.uuid4()
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, email, password_hash, role, is_active, "
                    "created_at, updated_at) "
                    "VALUES (:id, :email, 'not-a-real-hash', CAST(:role AS user_role), true, "
                    "now(), now())"
                ),
                {"id": user_id, "email": email, "role": role},
            )
    finally:
        engine.dispose()
    return user_id


def _roles_by_email(url: str) -> dict[str, str]:
    """Return {email: role} for every user, with the role read back as text."""
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            rows = conn.execute(text("SELECT email, role::text FROM users")).all()
    finally:
        engine.dispose()
    return {email: role for email, role in rows}


def _enum_labels(url: str) -> list[str]:
    """Return the labels of the user_role enum in declaration order."""
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
                    "WHERE t.typname = 'user_role' ORDER BY e.enumsortorder"
                )
            ).all()
    finally:
        engine.dispose()
    return [label for (label,) in rows]


def test_upgrade_turns_managers_into_reps_and_leaves_the_enum_with_rep_and_admin(
    migration_0045_url: str,
) -> None:
    """A manager becomes a rep, rep and admin are untouched, and the enum is (rep, admin)."""
    cfg = _alembic_config(migration_0045_url)
    command.upgrade(cfg, "0044")
    assert _enum_labels(migration_0045_url) == ["rep", "manager", "admin"]
    _insert_user(migration_0045_url, "manager@example.com", "manager")
    _insert_user(migration_0045_url, "rep@example.com", "rep")
    _insert_user(migration_0045_url, "admin@example.com", "admin")

    command.upgrade(cfg, "0045")

    assert _roles_by_email(migration_0045_url) == {
        "manager@example.com": "rep",
        "rep@example.com": "rep",
        "admin@example.com": "admin",
    }
    assert _enum_labels(migration_0045_url) == ["rep", "admin"]


def test_downgrade_restores_the_three_value_enum_and_keeps_former_managers_as_reps(
    migration_0045_url: str,
) -> None:
    """Downgrade brings back the manager label; users converted to rep stay rep."""
    cfg = _alembic_config(migration_0045_url)
    command.upgrade(cfg, "0045")
    _insert_user(migration_0045_url, "admin@example.com", "admin")

    command.downgrade(cfg, "0044")

    assert _enum_labels(migration_0045_url) == ["rep", "manager", "admin"]
    assert _roles_by_email(migration_0045_url) == {"admin@example.com": "admin"}
