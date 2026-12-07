"""add the campaign status "pending_admin_approval"

Schema change: campaigns.status may now hold "pending_admin_approval", so the VARCHAR grows from
15 to 22 characters and ck_campaigns_status_valid is rebuilt with the new value.
Needed by the campaign execution monitor: when a paused campaign's unsent emails are edited the
campaign waits for an admin to approve the changes, and resume stays blocked until then.
Mirrors app.campaigns.models.Campaign; the model tests fail if the two drift.

Risks:
- Locking: widening a VARCHAR is metadata-only; dropping and re-adding the CHECK scans the
  (small) campaigns table once under a short lock.
- Data: no rows are changed.
- Reversibility: downgrade() moves any "pending_admin_approval" campaign back to "paused" (its
  edits stay stored, only the approval gate is lost), then restores the 15-character column and
  the old CHECK. Nothing else is lost.
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONSTRAINT_NAME = "ck_campaigns_status_valid"
OLD_STATUSES = (
    "draft",
    "generating",
    "awaiting_review",
    "approved",
    "running",
    "paused",
    "completed",
    "cancelled",
)
NEW_STATUSES = (*OLD_STATUSES, "pending_admin_approval")
OLD_LENGTH = 15
NEW_LENGTH = 22


def _in_list(values: Sequence[str]) -> str:
    """The CHECK expression limiting campaigns.status to the given values."""
    return "status IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def upgrade() -> None:
    """Widen the column, then allow the new status in the CHECK."""
    op.drop_constraint(CONSTRAINT_NAME, "campaigns", type_="check")
    op.alter_column(
        "campaigns",
        "status",
        existing_type=sa.String(length=OLD_LENGTH),
        type_=sa.String(length=NEW_LENGTH),
        existing_nullable=False,
        existing_server_default=sa.text("'draft'"),
    )
    op.create_check_constraint(CONSTRAINT_NAME, "campaigns", _in_list(NEW_STATUSES))


def downgrade() -> None:
    """Return pending campaigns to paused, then restore the old column and CHECK."""
    op.execute("UPDATE campaigns SET status = 'paused' WHERE status = 'pending_admin_approval'")
    op.drop_constraint(CONSTRAINT_NAME, "campaigns", type_="check")
    op.alter_column(
        "campaigns",
        "status",
        existing_type=sa.String(length=NEW_LENGTH),
        type_=sa.String(length=OLD_LENGTH),
        existing_nullable=False,
        existing_server_default=sa.text("'draft'"),
    )
    op.create_check_constraint(CONSTRAINT_NAME, "campaigns", _in_list(OLD_STATUSES))
