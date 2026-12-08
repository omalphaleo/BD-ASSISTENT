"""move the approval request from the campaign to each lead's sequence (waiting_for_approval)

Schema change: email_sequences gets approval_requested_at (timestamptz, NULL) and
approval_feedback (text, NULL); email_sequences.status is widened from VARCHAR(15) to VARCHAR(20)
and both status CHECK constraints also allow 'waiting_for_approval'. campaigns.status is already
VARCHAR(22) since 0026 (pending_admin_approval), which fits the new value, so it is not altered.
Needed for the per-lead approval flow (T-224): the rep requests approval for one lead, the admin
approves or sends back that lead only, and the campaign shows "Waiting for Approval" while any
lead waits. The campaign-level columns of migrations 0022 and 0029 (drafts_approved_at,
drafts_approved_by_id, approval_requested_at, approval_feedback) stay in place but are no longer
read or written (expand-then-contract); a later migration drops them.

Data step: a campaign with an open campaign-level request becomes waiting_for_approval and every
Ready sequence of it becomes waiting_for_approval with the request time; a campaign whose request
was sent back copies that feedback onto its Ready sequences. Approved campaigns need no change,
their sequences are already approved.

Risks:
- Locking: ALTER COLUMN TYPE to a longer VARCHAR is metadata-only in PostgreSQL; the CHECK
  replacements scan the two tables once under a short lock.
- Reversibility: downgrade() turns waiting sequences back to Ready and waiting campaigns back to
  awaiting_review, restores campaigns to exactly its state after 0026 (CHECK list with
  pending_admin_approval, VARCHAR(22) untouched), narrows email_sequences.status to 15 and drops
  the new columns (per-lead requests and feedback are lost).
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CAMPAIGN_STATUSES = (
    "draft",
    "generating",
    "awaiting_review",
    "approved",
    "running",
    "paused",
    "completed",
    "cancelled",
    "pending_admin_approval",  # added by 0026 (campaign changes while paused)
)
SEQUENCE_STATUSES = ("generating", "ready", "needs_attention", "approved", "rejected")
WAITING = "waiting_for_approval"


def _in_list(column: str, values: Sequence[str]) -> str:
    """The CHECK expression limiting a column to the given values."""
    return f"{column} IN (" + ", ".join(repr(value) for value in values) + ")"


def _replace_status_check(table: str, name: str, values: Sequence[str]) -> None:
    """Drop and recreate a table's status CHECK with a new value list."""
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, _in_list("status", values))


def upgrade() -> None:
    """Add the per-lead columns, allow the new status and move open requests to the leads."""
    op.add_column("email_sequences", sa.Column("approval_requested_at", sa.DateTime(timezone=True)))
    op.add_column("email_sequences", sa.Column("approval_feedback", sa.Text()))
    # Widen first: 'waiting_for_approval' (20) does not fit the old VARCHAR(15). campaigns.status
    # is VARCHAR(22) already (0026), so only email_sequences changes.
    op.alter_column(
        "email_sequences", "status", type_=sa.String(length=20), existing_nullable=False
    )
    _replace_status_check("campaigns", "ck_campaigns_status_valid", (*CAMPAIGN_STATUSES, WAITING))
    _replace_status_check(
        "email_sequences", "ck_email_sequences_status_valid", (*SEQUENCE_STATUSES, WAITING)
    )
    # Open campaign-level requests become per-lead requests on the Ready sequences.
    op.execute(
        """
        UPDATE email_sequences AS s
        SET status = 'waiting_for_approval', approval_requested_at = c.approval_requested_at
        FROM campaign_leads AS l, campaigns AS c
        WHERE l.id = s.campaign_lead_id AND c.id = l.campaign_id
          AND c.approval_requested_at IS NOT NULL AND s.status = 'ready'
        """
    )
    op.execute(
        """
        UPDATE campaigns SET status = 'waiting_for_approval'
        WHERE approval_requested_at IS NOT NULL AND status = 'awaiting_review'
        """
    )
    # A request that was sent back keeps its feedback, now on each Ready lead.
    op.execute(
        """
        UPDATE email_sequences AS s
        SET approval_feedback = c.approval_feedback
        FROM campaign_leads AS l, campaigns AS c
        WHERE l.id = s.campaign_lead_id AND c.id = l.campaign_id
          AND c.approval_requested_at IS NULL AND c.approval_feedback IS NOT NULL
          AND s.status = 'ready'
        """
    )


def downgrade() -> None:
    """Undo the new status and columns; open per-lead requests and feedback are lost."""
    op.execute("UPDATE email_sequences SET status = 'ready' WHERE status = 'waiting_for_approval'")
    op.execute(
        "UPDATE campaigns SET status = 'awaiting_review' WHERE status = 'waiting_for_approval'"
    )
    _replace_status_check("campaigns", "ck_campaigns_status_valid", CAMPAIGN_STATUSES)
    _replace_status_check("email_sequences", "ck_email_sequences_status_valid", SEQUENCE_STATUSES)
    op.alter_column(
        "email_sequences", "status", type_=sa.String(length=15), existing_nullable=False
    )
    op.drop_column("email_sequences", "approval_feedback")
    op.drop_column("email_sequences", "approval_requested_at")
