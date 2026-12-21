"""add email_sequences.used_knowledge_item_ids and update untouched knowledge instructions (T-618)

Schema change: `email_sequences` gets `used_knowledge_item_ids` (JSONB, NOT NULL, default an empty
list), the ids of the supplied knowledge items the model reports it used. `knowledge_item_ids`
keeps the SUPPLIED ids. Data change: replaces the default AI writing instructions of
first_email.relevance and first_email.proof_point with wording that says to use only a supplied
item of the right role and to leave the proof point out when nothing fits. A section is updated
only when its content still equals the previous built-in default, so anything an admin edited is
left untouched. Each updated structure gets the next config_versions snapshot. Same pattern as
migration 0025. Needed because content/seed_defaults.py only creates missing structures and never
updates existing rows.

Risks:
- Locking: ADD COLUMN with a constant default is a metadata-only change on current PostgreSQL;
  the section updates touch at most two rows and insert at most two config_versions rows.
- Data: existing sequences get an empty list (nothing recorded as used); no draft text changes.
- Reversibility: downgrade() drops the column (the recorded used ids are lost) and reverts any
  section still holding the new default text to the old default, leaving edited sections alone.
- created_at / updated_at use the database clock: migrations run outside the app (core.clock).
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0048
Revises: 0047
Create Date: 2026-12-21
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0048"
down_revision: str | None = "0047"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (step, section_name, old_content, new_content), duplicated here because migrations must not
# import app.content.defaults, which may change later.
SECTION_UPDATES: tuple[tuple[str, str, str, str], ...] = (
    (
        "first_email",
        "relevance",
        "Write 2 to 3 sentences linking one Alphaleo offering to this lead's likely need.",
        "Write 2 to 3 sentences linking one Alphaleo offering to this lead's likely need. You may "
        "use a supplied knowledge item with role offering when it fits; otherwise write it "
        "without one.",
    ),
    (
        "first_email",
        "proof_point",
        "Optionally add one proof point taken only from the approved knowledge items supplied; "
        "leave it out when none fits.",
        "Optionally add one proof point taken only from a supplied knowledge item with role "
        "proof, and only when it directly fits this lead's industry or need. Leave this section "
        "out entirely when none fits.",
    ),
)


def _apply_updates(reverse: bool = False) -> None:
    """Update untouched structure sections and append a config_versions snapshot per change."""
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
            continue  # Already updated or customized by an admin: never touched.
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
    """Add the used-items column and update untouched default instructions."""
    # The items the model reports it used; the supplied ones stay in knowledge_item_ids.
    op.add_column(
        "email_sequences",
        sa.Column(
            "used_knowledge_item_ids",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    _apply_updates(reverse=False)


def downgrade() -> None:
    """Revert untouched new instructions and drop the column (its recorded ids are lost)."""
    _apply_updates(reverse=True)
    op.drop_column("email_sequences", "used_knowledge_item_ids")
