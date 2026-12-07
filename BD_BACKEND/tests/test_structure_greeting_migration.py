"""Tests for migration 0022 (updating untouched default AI section instructions, T-290).

Runs on its own throwaway database so downgrading to 0021 and upgrading to 0022 never alters
the shared test database.
"""

import json
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.content.defaults import DEFAULT_STRUCTURES
from app.content.models import EmailStructureStep

BACKEND_DIR = Path(__file__).resolve().parent.parent


def alembic_config(url: str) -> Config:
    """Build an Alembic Config that targets the given database URL instead of DATABASE_URL."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


OLD_INSTRUCTIONS: dict[tuple[str, str], str] = {
    (
        "first_email",
        "opening",
    ): "Write 1 to 2 sentences specific to this lead (their role, company or situation).",
    (
        "follow_up_1",
        "body",
    ): "Write a short follow-up with a new angle or benefit that does not repeat the first email.",
    ("follow_up_2", "close"): "Write a short, friendly close.",
}


@pytest.fixture
def migration_0022_url(test_database_url: str) -> Iterator[str]:
    """Create a throwaway "<name>_m0022" database, yield its URL, then drop it."""
    shared_url = make_url(test_database_url)
    name = f"{shared_url.database}_m0022"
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


def _seed_old_structures(url: str, *, customize_follow_up_1: bool = False) -> None:
    """Insert the three structures at 0021 with the pre-0022 default instructions and v1."""
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            for default in DEFAULT_STRUCTURES:
                structure_id = uuid.uuid4()
                conn.execute(
                    text(
                        "INSERT INTO email_structures "
                        "(id, step, name, min_words, max_words, created_at, updated_at) "
                        "VALUES (:id, :step, :name, :min_words, :max_words, now(), now())"
                    ),
                    {
                        "id": structure_id,
                        "step": default.step.value,
                        "name": default.name,
                        "min_words": default.min_words,
                        "max_words": default.max_words,
                    },
                )
                snapshot_sections = []
                for sec in default.sections:
                    content = OLD_INSTRUCTIONS.get((default.step.value, sec.name), sec.content)
                    if (
                        customize_follow_up_1
                        and default.step == EmailStructureStep.FOLLOW_UP_1
                        and sec.name == "body"
                    ):
                        content = "Admin customized follow-up instruction."
                    conn.execute(
                        text(
                            "INSERT INTO structure_sections "
                            "(id, structure_id, position, kind, name, content, max_chars, "
                            "is_optional, created_at, updated_at) "
                            "VALUES (:id, :structure_id, :position, :kind, :name, :content, "
                            ":max_chars, :is_optional, now(), now())"
                        ),
                        {
                            "id": uuid.uuid4(),
                            "structure_id": structure_id,
                            "position": sec.position,
                            "kind": sec.kind.value,
                            "name": sec.name,
                            "content": content,
                            "max_chars": sec.max_chars,
                            "is_optional": sec.is_optional,
                        },
                    )
                    snapshot_sections.append(
                        {
                            "name": sec.name,
                            "position": sec.position,
                            "kind": sec.kind.value,
                            "content": content,
                            "max_chars": sec.max_chars,
                            "is_optional": sec.is_optional,
                        }
                    )
                snapshot = {
                    "step": default.step.value,
                    "name": default.name,
                    "min_words": default.min_words,
                    "max_words": default.max_words,
                    "sections": snapshot_sections,
                }
                conn.execute(
                    text(
                        "INSERT INTO config_versions "
                        "(id, config_type, config_id, version_number, snapshot, "
                        "created_by, created_at) "
                        "VALUES (:id, 'email_structure', :config_id, 1, CAST(:snapshot AS jsonb), "
                        "NULL, now())"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "config_id": structure_id,
                        "snapshot": json.dumps(snapshot),
                    },
                )
    finally:
        engine.dispose()


def _read_sections_and_versions(
    url: str,
) -> tuple[dict[tuple[str, str], str], dict[str, list[tuple[int, dict[str, object]]]]]:
    """Read section contents keyed by (step, name) and email_structure versions by step."""
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            section_rows = conn.execute(
                text(
                    "SELECT es.step, ss.name, ss.content "
                    "FROM structure_sections ss "
                    "JOIN email_structures es ON es.id = ss.structure_id"
                )
            ).all()
            version_rows = conn.execute(
                text(
                    "SELECT es.step, cv.version_number, cv.snapshot "
                    "FROM config_versions cv "
                    "JOIN email_structures es ON es.id = cv.config_id "
                    "WHERE cv.config_type = 'email_structure' "
                    "ORDER BY es.step, cv.version_number"
                )
            ).all()
        sections = {(r.step, r.name): r.content for r in section_rows}
        versions: dict[str, list[tuple[int, dict[str, object]]]] = {}
        for r in version_rows:
            versions.setdefault(r.step, []).append((r.version_number, r.snapshot))
        return sections, versions
    finally:
        engine.dispose()


def test_migration_0022_updates_all_three_untouched_sections_and_downgrades(
    migration_0022_url: str,
) -> None:
    """0022 updates all three untouched defaults, writes v2 snapshots, and reverts cleanly."""
    cfg = alembic_config(migration_0022_url)
    command.upgrade(cfg, "0021")
    _seed_old_structures(migration_0022_url, customize_follow_up_1=False)

    command.upgrade(cfg, "0022")
    sections, versions = _read_sections_and_versions(migration_0022_url)

    expected_new = {
        (structure.step.value, sec.name): sec.content
        for structure in DEFAULT_STRUCTURES
        for sec in structure.sections
        if (structure.step.value, sec.name) in OLD_INSTRUCTIONS
    }
    for (step, sec_name), expected in expected_new.items():
        assert sections[(step, sec_name)] == expected
        assert [v for v, _ in versions[step]] == [1, 2]
        v2_sections = {
            item["name"]: item["content"]
            for item in versions[step][1][1]["sections"]  # type: ignore[index]
        }
        assert v2_sections[sec_name] == expected

    # Re-running upgrade is idempotent and downgrade reverts all three untouched sections.
    command.upgrade(cfg, "0022")
    command.downgrade(cfg, "0021")
    reverted, _ = _read_sections_and_versions(migration_0022_url)
    for (step, sec_name), old_text in OLD_INSTRUCTIONS.items():
        assert reverted[(step, sec_name)] == old_text


def test_migration_0022_leaves_admin_edited_section_untouched(
    migration_0022_url: str,
) -> None:
    """0022 skips sections whose content no longer matches the old default."""
    cfg = alembic_config(migration_0022_url)
    command.upgrade(cfg, "0021")
    _seed_old_structures(migration_0022_url, customize_follow_up_1=True)

    command.upgrade(cfg, "0022")
    sections, versions = _read_sections_and_versions(migration_0022_url)

    assert sections[("follow_up_1", "body")] == "Admin customized follow-up instruction."
    assert [v for v, _ in versions["follow_up_1"]] == [1]
    assert [v for v, _ in versions["first_email"]] == [1, 2]
    assert [v for v, _ in versions["follow_up_2"]] == [1, 2]

    command.downgrade(cfg, "0021")
    reverted, _ = _read_sections_and_versions(migration_0022_url)
    assert reverted[("follow_up_1", "body")] == "Admin customized follow-up instruction."
