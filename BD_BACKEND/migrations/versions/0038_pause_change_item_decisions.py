"""add a per-item decision to pause changes (status, feedback, reviewer, time)

Schema change: campaign_pause_changes gains status (pending, approved, rejected; default
pending), admin_feedback, reviewed_by_id (FK users, SET NULL) and reviewed_at. Needed so an admin
can approve one edited email or removed lead and reject another instead of deciding the whole
pause at once (T-367); the session resolves when no item is pending.

Risks:
- Locking: ADD COLUMN with a constant default and a CHECK on a small table; brief.
- Data: rows of sessions that were already approved are backfilled to "approved" so they do not
  look pending; all other existing rows stay "pending". downgrade() drops the four columns, so
  per-item decisions and feedback are lost (the session-level decision is kept).
- Never edit this migration after it is applied.

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0038"
down_revision: str | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the decision columns, backfill approved sessions and add the status CHECK."""
    op.add_column(
        "campaign_pause_changes",
        sa.Column("status", sa.String(8), server_default=sa.text("'pending'"), nullable=False),
    )
    op.add_column("campaign_pause_changes", sa.Column("admin_feedback", sa.Text(), nullable=True))
    op.add_column(
        "campaign_pause_changes", sa.Column("reviewed_by_id", sa.Uuid(as_uuid=True), nullable=True)
    )
    op.add_column(
        "campaign_pause_changes",
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_campaign_pause_changes_reviewed_by",
        "campaign_pause_changes",
        "users",
        ["reviewed_by_id"],
        ["id"],
        ondelete="SET NULL",
    )
    # Items of an already approved pause were approved with it.
    op.execute(
        "UPDATE campaign_pause_changes c SET status = 'approved',"
        " reviewed_by_id = s.reviewed_by_id,"
        " reviewed_at = s.reviewed_at FROM campaign_pause_sessions s"
        " WHERE c.session_id = s.id AND s.status = 'approved'"
    )
    op.create_check_constraint(
        "ck_campaign_pause_changes_status_valid",
        "campaign_pause_changes",
        "status IN ('pending', 'approved', 'rejected')",
    )


def downgrade() -> None:
    """Drop the decision columns (per-item decisions and feedback are lost)."""
    op.drop_constraint(
        "ck_campaign_pause_changes_status_valid", "campaign_pause_changes", type_="check"
    )
    op.drop_constraint(
        "fk_campaign_pause_changes_reviewed_by", "campaign_pause_changes", type_="foreignkey"
    )
    for column in ("reviewed_at", "reviewed_by_id", "admin_feedback", "status"):
        op.drop_column("campaign_pause_changes", column)
