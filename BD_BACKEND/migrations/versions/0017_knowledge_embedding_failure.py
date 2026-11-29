"""add embedding_failed_at and embedding_error_class to knowledge_items

Schema change: knowledge_items gains two nullable columns that record when the embedding job gave
up on an item and which kind of error stopped it. Needed because a failed embedding must keep the
item out of retrieval and show its status to admins (m4.md section 3.1), and no earlier table can
hold that: knowledge_embeddings.embedding is NOT NULL, so a failed attempt leaves no row. The
columns hold a timestamp and an exception class name only, never item text or provider messages.
Mirrors app.content.models.KnowledgeItem; the model tests fail if the two drift.

Risks:
- Locking: ADD COLUMN with no default is metadata-only in PostgreSQL, so no table rewrite.
- Data: no rows are changed; every existing item keeps NULL in both columns ("never failed").
- Reversibility: downgrade() drops both columns, so every recorded failure is lost and cannot be
  restored (the items and their embeddings are untouched).
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the two nullable failure columns."""
    # Nullable on purpose: NULL means the embedding job has not failed for this item.
    op.add_column(
        "knowledge_items",
        sa.Column("embedding_failed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "knowledge_items",
        sa.Column("embedding_error_class", sa.String(length=100), nullable=True),
    )


def downgrade() -> None:
    """Drop the failure columns; the recorded failures cannot be restored."""
    op.drop_column("knowledge_items", "embedding_error_class")
    op.drop_column("knowledge_items", "embedding_failed_at")
