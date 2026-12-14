"""add the optional rep note to a per-lead approval request

Schema change: email_sequences gets approval_request_note (text, nullable) with a CHECK that its
length is at most 500 characters. Needed so a rep can explain a special-approval request to the
admin (T-247); NULL means no note, so every existing sequence and request keeps working. The
application clears the note whenever the request closes (approve, reject, cancel, send back).

Risks:
- Locking: adding a nullable column without a default is metadata-only; the CHECK is added on a
  column that is all NULL, so the validating scan is quick (brief ACCESS EXCLUSIVE lock).
- Data: no backfill. downgrade() drops the column, so any stored notes are lost (the requests
  themselves stay open, only their notes disappear). Nothing else is touched.
- Renumbered from 0034 to 0036 (T-251) because two branches both created a 0034, which left
  Alembic with two heads. A database that already ran this migration as 0034 (the main branch)
  must be re-stamped to 0036 before upgrading, or this migration fails on the existing column.
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECK_NAME = "ck_email_sequences_approval_request_note_length"


def upgrade() -> None:
    """Add the nullable note column, then the length CHECK."""
    op.add_column("email_sequences", sa.Column("approval_request_note", sa.Text(), nullable=True))
    # 500 matches MAX_APPROVAL_NOTE_CHARS in app/campaigns/models.py and the request schema.
    op.create_check_constraint(
        CHECK_NAME,
        "email_sequences",
        "approval_request_note IS NULL OR char_length(approval_request_note) <= 500",
    )


def downgrade() -> None:
    """Drop the CHECK and the column; stored notes cannot be restored."""
    op.drop_constraint(CHECK_NAME, "email_sequences", type_="check")
    op.drop_column("email_sequences", "approval_request_note")
