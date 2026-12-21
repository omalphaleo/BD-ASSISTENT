"""Tests for migration 0048: used_knowledge_item_ids column and updated default instructions.

Needed because the migration changes stored admin-visible text: it must replace the relevance and
proof point instructions only where they still equal the OLD built-in default (admin-edited text
is never touched), add the NOT NULL used-items column with an empty-list default, and downgrade
cleanly. Every section row is compared before and after, so the test names exactly which rows
changed. config_versions is counted per config type: a freshly migrated database already holds an
unrelated industry_profile snapshot (migration 0021 creates the Retail profile), which is not
the migration's business. Runs on its own throwaway database so the shared test database is never
downgraded.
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

BACKEND_DIR = Path(__file__).resolve().parent.parent

OLD_RELEVANCE = "Write 2 to 3 sentences linking one Alphaleo offering to this lead's likely need."
OLD_PROOF = (
    "Optionally add one proof point taken only from the approved knowledge items supplied; "
    "leave it out when none fits."
)
ADMIN_TEXT = "Admin wrote this proof point instruction."


def _config(url: str) -> Config:
    """An Alembic Config targeting the given database URL instead of DATABASE_URL."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


@pytest.fixture
def migration_0048_url(test_database_url: str) -> Iterator[str]:
    """Create a throwaway "<name>_m0048" database, yield its URL, then drop it."""
    shared_url = make_url(test_database_url)
    name = f"{shared_url.database}_m0048"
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


SectionKey = tuple[str, str]  # (structure step, section name)


def _insert_structure(url: str, step: str, sections: dict[str, str]) -> None:
    """Insert one structure at 0047 with version 1; `sections` maps a section name to its text.

    Sections of the real first-email defaults keep their default text unless `sections` gives
    another; a step that is not the first email gets exactly the sections given.
    """
    rows: list[tuple[int, str, str, str, int | None, bool]] = []
    if step == "first_email":
        first = next(s for s in DEFAULT_STRUCTURES if s.step.value == step)
        for sec in first.sections:
            content = sections.get(sec.name, sec.content)
            rows.append(
                (sec.position, sec.kind.value, sec.name, content, sec.max_chars, sec.is_optional)
            )
    else:
        for position, (name, content) in enumerate(sections.items(), start=1):
            rows.append((position, "ai", name, content, None, False))
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            structure_id = uuid.uuid4()
            conn.execute(
                text(
                    "INSERT INTO email_structures (id, step, name, min_words, max_words, "
                    "created_at, updated_at) VALUES (:id, :step, :name, NULL, 100, now(), now())"
                ),
                {"id": structure_id, "step": step, "name": step},
            )
            for position, kind, name, content, max_chars, optional in rows:
                conn.execute(
                    text(
                        "INSERT INTO structure_sections (id, structure_id, position, kind, name, "
                        "content, max_chars, is_optional, created_at, updated_at) VALUES "
                        "(:id, :sid, :pos, :kind, :name, :content, :max_chars, :opt, now(), now())"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "sid": structure_id,
                        "pos": position,
                        "kind": kind,
                        "name": name,
                        "content": content,
                        "max_chars": max_chars,
                        "opt": optional,
                    },
                )
            conn.execute(
                text(
                    "INSERT INTO config_versions (id, config_type, config_id, version_number, "
                    "snapshot, created_by, created_at) VALUES (:id, 'email_structure', :cid, 1, "
                    "CAST(:snap AS jsonb), NULL, now())"
                ),
                {"id": uuid.uuid4(), "cid": structure_id, "snap": json.dumps({"sections": []})},
            )
    finally:
        engine.dispose()


def _seed(url: str, *, proof_text: str) -> None:
    """The first email with the OLD relevance and `proof_text`, plus a follow-up whose "body"
    holds the OLD proof text under a different section key (it must never be touched)."""
    _insert_structure(url, "first_email", {"relevance": OLD_RELEVANCE, "proof_point": proof_text})
    _insert_structure(url, "follow_up_1", {"body": OLD_PROOF})


def _read(url: str) -> tuple[dict[SectionKey, str], dict[str, int], bool]:
    """Every section text by (step, name), config_versions counted per type, and column presence."""
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            sections = {
                (r.step, r.name): r.content
                for r in conn.execute(
                    text(
                        "SELECT es.step, ss.name, ss.content FROM structure_sections ss "
                        "JOIN email_structures es ON es.id = ss.structure_id"
                    )
                ).all()
            }
            versions = {
                r.config_type: r.n
                for r in conn.execute(
                    text("SELECT config_type, count(*) AS n FROM config_versions GROUP BY 1")
                ).all()
            }
            has_column = bool(
                conn.execute(
                    text(
                        "SELECT count(*) FROM information_schema.columns WHERE "
                        "table_name = 'email_sequences' AND column_name = "
                        "'used_knowledge_item_ids'"
                    )
                ).scalar_one()
            )
        return sections, versions, has_column
    finally:
        engine.dispose()


def _changed(before: dict[SectionKey, str], after: dict[SectionKey, str]) -> set[SectionKey]:
    """The (step, section) rows whose text differs between two reads."""
    assert before.keys() == after.keys()
    return {key for key in before if before[key] != after[key]}


def _new_texts() -> dict[str, str]:
    """The current built-in relevance and proof point instructions (the migration's targets)."""
    first = next(s for s in DEFAULT_STRUCTURES if s.step.value == "first_email")
    return {s.name: s.content for s in first.sections if s.name in ("relevance", "proof_point")}


RELEVANCE_KEY: SectionKey = ("first_email", "relevance")
PROOF_KEY: SectionKey = ("first_email", "proof_point")
OTHER_KEY: SectionKey = ("follow_up_1", "body")


def test_untouched_defaults_are_updated_the_column_is_added_and_downgrade_reverts(
    migration_0048_url: str,
) -> None:
    """Exactly relevance and proof_point of the first email change; nothing else does."""
    cfg = _config(migration_0048_url)
    command.upgrade(cfg, "0047")
    _seed(migration_0048_url, proof_text=OLD_PROOF)
    before, versions_before, _ = _read(migration_0048_url)

    command.upgrade(cfg, "0048")
    after, versions_after, has_column = _read(migration_0048_url)

    assert _changed(before, after) == {RELEVANCE_KEY, PROOF_KEY}
    assert after[RELEVANCE_KEY] == _new_texts()["relevance"]
    assert after[PROOF_KEY] == _new_texts()["proof_point"]
    # The same old text under another section key (follow_up_1.body) is untouched, byte for byte.
    assert after[OTHER_KEY] == OLD_PROOF
    # One snapshot per updated section, for the email_structure type only.
    assert versions_after["email_structure"] == versions_before["email_structure"] + 2
    assert {k: v for k, v in versions_after.items() if k != "email_structure"} == {
        k: v for k, v in versions_before.items() if k != "email_structure"
    }
    assert has_column

    command.downgrade(cfg, "0047")
    reverted, _, has_column = _read(migration_0048_url)
    assert reverted == before
    assert not has_column


def test_an_admin_edited_instruction_is_never_touched(migration_0048_url: str) -> None:
    """The edited proof point text is byte-for-byte unchanged after upgrade and after downgrade."""
    cfg = _config(migration_0048_url)
    command.upgrade(cfg, "0047")
    _seed(migration_0048_url, proof_text=ADMIN_TEXT)
    before, versions_before, _ = _read(migration_0048_url)

    command.upgrade(cfg, "0048")
    after, versions_after, _ = _read(migration_0048_url)

    # Updated: only first_email.relevance. Untouched: the edited proof point, follow_up_1.body
    # and every other section.
    assert _changed(before, after) == {RELEVANCE_KEY}
    assert after[RELEVANCE_KEY] == _new_texts()["relevance"]
    assert after[PROOF_KEY].encode() == ADMIN_TEXT.encode()
    assert after[OTHER_KEY] == OLD_PROOF
    assert versions_after["email_structure"] == versions_before["email_structure"] + 1

    command.downgrade(cfg, "0047")
    reverted, _, _ = _read(migration_0048_url)
    assert reverted == before
    assert reverted[PROOF_KEY].encode() == ADMIN_TEXT.encode()
