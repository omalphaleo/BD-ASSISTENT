"""add validation_results.spans for inline highlighting of flagged text

Schema change: validation_results gets a NOT NULL JSONB column `spans` (default an empty list)
holding the substrings each automatic check flagged: {field, start, end, matched_text, blocking}.
Needed by the Draft Review screen (T-343): it highlights the exact offending text in the subject,
body and editor instead of only showing a message.
Mirrors app.campaigns.models.ValidationResult; the model tests fail if the two drift.

Risks:
- Locking: adding a column with a constant default is metadata-only on PostgreSQL 11+.
- Data: existing rows get `[]`, so old drafts show their messages without highlights until the
  draft is re-checked (any edit or regeneration re-runs the checks).
- Reversibility: downgrade() drops the column, which discards the stored spans; they are
  derived data and are rebuilt by the next validation run.
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the spans column; existing results start with no spans."""
    op.add_column(
        "validation_results",
        sa.Column("spans", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    )


def downgrade() -> None:
    """Drop the spans column (derived data, rebuilt by the next validation run)."""
    op.drop_column("validation_results", "spans")
