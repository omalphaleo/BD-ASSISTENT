"""add campaigns.scheduled_start_at, the 15-minute start slot a rep picked

Schema change: campaigns gets scheduled_start_at (timestamptz, NULL). Needed so a rep can start
or resume a campaign at a chosen 15-minute slot inside the sending window; planning (and resume)
never queues the first email before it, and the scheduler already holds a message until its
planned_for, so nothing else changes.

Risks:
- Locking: a nullable column without a default is metadata-only, so no table rewrite.
- Data: no backfill; every existing campaign keeps NULL, which means "start now" as before.
- Reversibility: downgrade() drops the column; the stored slots are lost (the planned_for of
  messages already created is kept, so queued sends are unaffected).
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the nullable start-slot column."""
    op.add_column(
        "campaigns", sa.Column("scheduled_start_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    """Drop the column (the picked slots are lost)."""
    op.drop_column("campaigns", "scheduled_start_at")
