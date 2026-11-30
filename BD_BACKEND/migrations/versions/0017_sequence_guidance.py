"""add guidance and knowledge_item_ids to email_sequences

Schema change: email_sequences gains two nullable JSONB columns, guidance (which voice, size
and industry guidance the engine applied) and knowledge_item_ids (the approved knowledge items
the draft may cite, at most five). Needed because the review screen shows the applied guidance
(D-113) and an edited draft is re-checked against the same allowed sources (check 5, M4-B4);
nothing stored them before. Mirrors app.campaigns.models.EmailSequence.

Risks:
- Locking: ADD COLUMN with no default is metadata-only in PostgreSQL, so it is quick.
- Data: no rows are changed. Sequences created before this revision keep NULL in both columns,
  which readers treat as "not recorded".
- Reversibility: downgrade() drops both columns, so every stored guidance summary and item id
  list is lost and cannot be restored (the drafts themselves are kept).
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the two nullable JSONB columns (expand-only; nothing reads them until B3 writes them)."""
    # Nullable on purpose: existing sequences have no recorded guidance or sources.
    op.add_column(
        "email_sequences",
        sa.Column("guidance", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "email_sequences",
        sa.Column("knowledge_item_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    """Drop both columns; the stored guidance and item ids cannot be restored."""
    op.drop_column("email_sequences", "knowledge_item_ids")
    op.drop_column("email_sequences", "guidance")
