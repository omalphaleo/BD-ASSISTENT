"""add the rep_view_access table (read-only rep-to-rep view links)

Schema change: new table rep_view_access(viewer_id, target_id, created_at). One row lets the
viewer rep READ the target rep's campaigns, review queue and outbox (T-220); editing, approving
and sending stay owner-only. Needed so two reps can see each other's work without sharing a login.

Risks:
- Locking: a new table, nothing existing is touched.
- Data: starts empty, so nobody gains access until an admin grants it.
- Reversibility: downgrade() drops the table and every grant; the audit log keeps the
  grant/revoke events.
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the link table; deleting either user removes their links (CASCADE)."""
    op.create_table(
        "rep_view_access",
        sa.Column("viewer_id", sa.Uuid(), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("viewer_id", "target_id", name="pk_rep_view_access"),
        sa.ForeignKeyConstraint(
            ["viewer_id"],
            ["users.id"],
            name="fk_rep_view_access_viewer_id_users",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["target_id"],
            ["users.id"],
            name="fk_rep_view_access_target_id_users",
            ondelete="CASCADE",
        ),
        # A rep never needs a link to themselves: they already see their own work.
        sa.CheckConstraint("viewer_id <> target_id", name="ck_rep_view_access_not_self"),
    )
    op.create_index("ix_rep_view_access_target_id", "rep_view_access", ["target_id"])


def downgrade() -> None:
    """Drop the table; every grant is lost (see the audit log)."""
    op.drop_index("ix_rep_view_access_target_id", table_name="rep_view_access")
    op.drop_table("rep_view_access")
