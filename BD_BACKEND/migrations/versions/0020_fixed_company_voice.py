"""apply the fixed Alphaleo company voice to the existing voice row

Data change: sets voice_settings (company_description, differentiator, tone, banned_words) to the
fixed Alphaleo wording and records it as the next config_versions snapshot (T-201). Needed because
the seed only fills an empty database, so a database created before the new defaults would keep
the old (empty) wording and the Voice tab would not change.

Risks:
- Locking: updates at most one row (the voice singleton) and inserts one version row.
- Data: any wording an admin typed into the four voice fields is overwritten; it stays in the
  earlier config_versions snapshots and can be restored from "Show history".
- Idempotent: nothing happens when the row already holds these values or does not exist.
- Reversibility: downgrade() is a no-op; the previous values remain in the version history.
- created_at uses the database clock because migrations run outside the app (core.clock).
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-01
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Must equal app.content.defaults.DEFAULT_VOICE (a migration must not import app code that may
# change later).
VOICE = {
    "company_description": (
        "Alphaleo is a technology consulting and digital transformation company that helps "
        "businesses modernise operations through Salesforce, CRM, AI, data engineering, cloud "
        "solutions, and system integration. It provides end-to-end services, from business "
        "consulting and technology strategy to implementation and managed services. The company "
        "focuses on delivering scalable technology solutions that improve business efficiency, "
        "customer experience, and growth."
    ),
    "differentiator": (
        "Salesforce expertise, customised business solutions, seamless integration "
        "capabilities, and ongoing technical support to ensure optimal performance and "
        "scalability."
    ),
    "tone": "Clear, practical, peer-to-peer.",
    "banned_words": ["guarantee 100%"],
}


def upgrade() -> None:
    """Overwrite the voice row and add a version snapshot, only when the values differ."""
    bind = op.get_bind()
    row = bind.execute(
        sa.text(
            "SELECT id, company_description, differentiator, tone, banned_words "
            "FROM voice_settings LIMIT 1"
        )
    ).first()
    if row is None:
        return  # Fresh database: the seed will create the voice with these values.
    current = {
        "company_description": row.company_description,
        "differentiator": row.differentiator,
        "tone": row.tone,
        "banned_words": list(row.banned_words),
    }
    if current == VOICE:
        return
    bind.execute(
        sa.text(
            "UPDATE voice_settings SET company_description = :cd, differentiator = :df, "
            "tone = :tn, banned_words = :bw, updated_at = now() WHERE id = :id"
        ),
        {
            "cd": VOICE["company_description"],
            "df": VOICE["differentiator"],
            "tn": VOICE["tone"],
            "bw": VOICE["banned_words"],  # text[] column, bound as a list
            "id": row.id,
        },
    )
    # Next version number for the voice, so the change shows in "Show history".
    bind.execute(
        sa.text(
            "INSERT INTO config_versions (config_type, config_id, version_number, snapshot, "
            "created_by, created_at) VALUES ('voice', :id, "
            "COALESCE((SELECT MAX(version_number) FROM config_versions "
            "WHERE config_type = 'voice' AND config_id = :id), 0) + 1, "
            "CAST(:snap AS jsonb), NULL, now())"
        ),
        {"id": row.id, "snap": json.dumps(VOICE)},
    )


def downgrade() -> None:
    """No-op: the earlier wording is kept in config_versions and restorable from the history."""
