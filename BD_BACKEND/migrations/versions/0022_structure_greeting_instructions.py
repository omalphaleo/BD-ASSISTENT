"""update untouched default AI section instructions to forbid duplicate greetings

Data change: replaces the default AI writing instructions in structure_sections for
first_email.opening, follow_up_1.body and follow_up_2.close with wording that forbids
repeating the greeting/salutation or adding a call to action or signature (T-290). Only updates a
section when its content still equals the previous built-in default, so anything an admin edited
is left untouched. Each updated structure gets the next config_versions snapshot so it shows in
"Show history". Needed because content/seed_defaults.py only creates missing structures and never
updates existing rows.

Risks:
- Locking: updates at most three structure_sections rows and inserts at most three config_versions
  rows; instant on a tiny table.
- Data: only sections holding the exact old default text are updated; edited ones are left alone.
  Idempotent on a re-run.
- Reversibility: downgrade() reverts any section still holding the new default text back to the
  old default text (and records a snapshot) without touching admin-edited sections.
- created_at / updated_at use the database clock: migrations run outside the app (core.clock).
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-04
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FOLLOW_UP_NEW = (
    "Write a concise follow-up message relevant to this lead's role and company. Do not start "
    "with a greeting or salutation (e.g., 'Hi ...') and do not add a call to action or "
    "signature—those sections are fixed and inserted automatically."
)

# (step, section_name, old_content, new_content) — duplicated here because migrations must not
# import app.content.defaults, which may change later.
SECTION_UPDATES: tuple[tuple[str, str, str, str], ...] = (
    (
        "first_email",
        "opening",
        "Write 1 to 2 sentences specific to this lead (their role, company or situation).",
        "Write 1 to 2 sentences specific to this lead (their role, company, or situation). Do "
        "not include a greeting or salutation (e.g., 'Hi ...') because the greeting is already "
        "inserted as a fixed section.",
    ),
    (
        "follow_up_1",
        "body",
        "Write a short follow-up with a new angle or benefit that does not repeat the first email.",
        _FOLLOW_UP_NEW,
    ),
    (
        "follow_up_2",
        "close",
        "Write a short, friendly close.",
        _FOLLOW_UP_NEW,
    ),
)


def _apply_updates(reverse: bool = False) -> None:
    """Update untouched structure sections and append a config_versions snapshot per structure."""
    bind = op.get_bind()
    for step, section_name, old_text, new_text in SECTION_UPDATES:
        source_text = new_text if reverse else old_text
        target_text = old_text if reverse else new_text
        structure = bind.execute(
            sa.text(
                "SELECT id, step, name, min_words, max_words "
                "FROM email_structures WHERE step = :step"
            ),
            {"step": step},
        ).first()
        if structure is None:
            continue  # Unseeded database; seed_defaults will create it with the current defaults.
        section = bind.execute(
            sa.text(
                "SELECT id FROM structure_sections "
                "WHERE structure_id = :structure_id AND name = :name AND kind = 'ai' "
                "AND content = :source_text"
            ),
            {"structure_id": structure.id, "name": section_name, "source_text": source_text},
        ).first()
        if section is None:
            continue  # Already updated or customized by an admin.
        bind.execute(
            sa.text(
                "UPDATE structure_sections SET content = :target_text, updated_at = now() "
                "WHERE id = :id"
            ),
            {"target_text": target_text, "id": section.id},
        )
        rows = bind.execute(
            sa.text(
                "SELECT name, position, kind, content, max_chars, is_optional "
                "FROM structure_sections WHERE structure_id = :structure_id ORDER BY position"
            ),
            {"structure_id": structure.id},
        ).all()
        snapshot = {
            "step": structure.step,
            "name": structure.name,
            "min_words": structure.min_words,
            "max_words": structure.max_words,
            "sections": [
                {
                    "name": row.name,
                    "position": row.position,
                    "kind": row.kind,
                    "content": row.content,
                    "max_chars": row.max_chars,
                    "is_optional": row.is_optional,
                }
                for row in rows
            ],
        }
        bind.execute(
            sa.text(
                "INSERT INTO config_versions (config_type, config_id, version_number, snapshot, "
                "created_by, created_at) VALUES ('email_structure', :id, "
                "COALESCE((SELECT MAX(version_number) FROM config_versions "
                "WHERE config_type = 'email_structure' AND config_id = :id), 0) + 1, "
                "CAST(:snapshot AS jsonb), NULL, now())"
            ),
            {"id": structure.id, "snapshot": json.dumps(snapshot)},
        )


def upgrade() -> None:
    """Update untouched default AI section instructions and snapshot each changed structure."""
    _apply_updates(reverse=False)


def downgrade() -> None:
    """Restore sections still holding the new default instruction back to the old default."""
    _apply_updates(reverse=True)
