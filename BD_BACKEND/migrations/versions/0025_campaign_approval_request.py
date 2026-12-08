"""add the campaign approval-request columns and the approval_requested notification type

Schema change: campaigns gets approval_requested_at (timestamptz, NULL) and approval_feedback
(text, NULL); the CHECK ck_notifications_type_valid also allows 'approval_requested'. Needed for
the request-approval flow (T-222): the rep requests, the admin approves or sends it back with
feedback, and the admin gets a bell alert. The approval itself is the existing
campaigns.drafts_approved_at, so no second approval flag is added.

Risks:
- Locking: two nullable columns without a default are metadata-only. Replacing the CHECK scans
  the small notifications table once under a short lock.
- Data: no backfill; every campaign starts with no request.
- Reversibility: downgrade() drops both columns (open requests and stored feedback are lost) and
  restores the old CHECK; it fails if an 'approval_requested' notification row exists, so those
  rows are deleted first.
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_TYPES = ("failed_send", "new_reply", "draft_needs_attention", "sla_reminder")
NEW_TYPES = (*OLD_TYPES, "approval_requested")


def _in_list(values: Sequence[str]) -> str:
    """The CHECK expression limiting notifications.type to the given values."""
    return "type IN (" + ", ".join(repr(v) for v in values) + ")"


def upgrade() -> None:
    """Add the request columns and widen the notification type CHECK."""
    op.add_column(
        "campaigns", sa.Column("approval_requested_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("campaigns", sa.Column("approval_feedback", sa.Text(), nullable=True))
    # The type column is VARCHAR(21); 'approval_requested' (18) fits, so only the CHECK changes.
    op.drop_constraint("ck_notifications_type_valid", "notifications", type_="check")
    op.create_check_constraint("ck_notifications_type_valid", "notifications", _in_list(NEW_TYPES))


def downgrade() -> None:
    """Drop the columns (open requests and feedback are lost) and restore the old CHECK."""
    op.execute("DELETE FROM notifications WHERE type = 'approval_requested'")
    op.drop_constraint("ck_notifications_type_valid", "notifications", type_="check")
    op.create_check_constraint("ck_notifications_type_valid", "notifications", _in_list(OLD_TYPES))
    op.drop_column("campaigns", "approval_feedback")
    op.drop_column("campaigns", "approval_requested_at")
