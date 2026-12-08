"""add the admin draft sign-off columns to campaigns

Schema change: campaigns gets drafts_approved_at (timestamptz, NULL) and drafts_approved_by_id
(uuid, NULL, foreign key to users). Needed because an admin must review and sign off a rep's
drafts before the rep's own approve actions work (T-205); NULL means "not signed off", so every
existing campaign starts unsigned.

Risks:
- Locking: two nullable columns without a default are a metadata-only change in PostgreSQL; the
  foreign key check scans nothing because every value is NULL.
- Data: no backfill. Campaigns whose sequences were already approved keep their approvals; the
  gate only blocks new approve actions on a campaign that has no sign-off.
- Reversibility: downgrade() drops both columns and with them every recorded sign-off (who
  signed off and when). The audit log still holds the events.
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022b"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the sign-off timestamp and the signing admin (both NULL = not signed off)."""
    op.add_column(
        "campaigns", sa.Column("drafts_approved_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("campaigns", sa.Column("drafts_approved_by_id", sa.Uuid(), nullable=True))
    # SET NULL: the sign-off survives if the admin row is ever removed.
    op.create_foreign_key(
        "fk_campaigns_drafts_approved_by_id_users",
        "campaigns",
        "users",
        ["drafts_approved_by_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Drop the sign-off columns; every recorded sign-off is lost (see the audit log)."""
    op.drop_constraint("fk_campaigns_drafts_approved_by_id_users", "campaigns", type_="foreignkey")
    op.drop_column("campaigns", "drafts_approved_by_id")
    op.drop_column("campaigns", "drafts_approved_at")
