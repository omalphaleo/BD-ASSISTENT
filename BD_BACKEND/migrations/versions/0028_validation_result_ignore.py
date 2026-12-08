"""add validation_results.ignored_at and ignored_by_user_id for the per-check Ignore action

Schema change: validation_results gets two nullable columns. `ignored_at` is set when a rep or
admin dismisses a failed, non-critical check in Draft Review (T-347); `ignored_by_user_id` says who.
Needed so an ignored check stops blocking approval while the lead stays visibly flagged in the
campaign list. Mirrors app.campaigns.models.ValidationResult; the model tests fail if they drift.

Risks:
- Locking: adding nullable columns without a default is metadata-only on PostgreSQL.
- Data: existing rows get NULL (nothing ignored), so no behaviour changes until someone ignores.
- Reversibility: downgrade() drops both columns, which discards who ignored what; any ignored
  check then blocks approval again until the draft is re-checked or fixed.
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the two ignore columns; every existing result starts as not ignored."""
    op.add_column(
        "validation_results", sa.Column("ignored_at", sa.DateTime(timezone=True), nullable=True)
    )
    # SET NULL keeps the ignore if the user row is ever removed (users are normally deactivated).
    op.add_column(
        "validation_results",
        sa.Column(
            "ignored_by_user_id",
            sa.Uuid(),
            sa.ForeignKey(
                "users.id", ondelete="SET NULL", name="fk_validation_results_ignored_by_user_id"
            ),
            nullable=True,
        ),
    )


def downgrade() -> None:
    """Drop both columns (the record of who ignored which check is lost)."""
    op.drop_column("validation_results", "ignored_by_user_id")
    op.drop_column("validation_results", "ignored_at")
