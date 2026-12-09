"""add email_sequences.approval_request_scope: lead request or whole-campaign request

Schema change: email_sequences gets approval_request_scope (text, NULL) with the CHECK
ck_email_sequences_approval_request_scope_valid allowing only 'campaign' and 'lead' (NULL passes
a CHECK, so "no open request" stays valid). Needed because the admin must tell a rep who asked
for the whole campaign at once (POST /campaigns/{id}/request-approval, scope 'campaign') from a
rep who asked for single leads (scope 'lead'), so the campaigns list and detail show the right
pills and "Approve full campaign" (T-235). The value is set when a request opens and cleared
whenever it closes (approve, send back, cancel, an edit that withdraws it).

Data step: every lead that is already waiting for approval gets 'lead', because before this
migration the only way to ask was one lead at a time.

Risks:
- Locking: ADD COLUMN of a nullable column without a default is metadata-only in PostgreSQL; the
  CHECK is validated by one scan of email_sequences under a short lock (the column is all NULL
  at that point, so it cannot fail). The backfill UPDATE touches only waiting rows.
- Reversibility: downgrade() drops the constraint and the column. The scope of every open
  request is lost (the requests themselves stay, they live in status and approval_requested_at).
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONSTRAINT = "ck_email_sequences_approval_request_scope_valid"


def upgrade() -> None:
    """Add the nullable scope column, limit its values and mark existing requests as 'lead'."""
    op.add_column("email_sequences", sa.Column("approval_request_scope", sa.Text(), nullable=True))
    op.create_check_constraint(
        CONSTRAINT,
        "email_sequences",
        "approval_request_scope IN ('campaign', 'lead')",
    )
    # Before this migration a request could only be made lead by lead.
    op.execute(
        "UPDATE email_sequences SET approval_request_scope = 'lead' "
        "WHERE status = 'waiting_for_approval'"
    )


def downgrade() -> None:
    """Drop the constraint and the column; the scope of open requests is lost."""
    op.drop_constraint(CONSTRAINT, "email_sequences", type_="check")
    op.drop_column("email_sequences", "approval_request_scope")
