"""add pause sessions and per-item pause changes, and two notification types

Schema change: new tables campaign_pause_sessions (one row per pause: mandatory reason, overall
change note, admin decision and feedback) and campaign_pause_changes (one row per edited email or
removed lead, with before/after AI-section text and a mandatory reason); notifications.type CHECK
is widened with changes_submitted and changes_decided (both fit VARCHAR(21)). Needed so an admin
sees exactly what a rep changed while a campaign was paused and approves it before resume (T-253).

Risks:
- Locking: only new tables plus a brief drop and recreate of the notifications CHECK.
- Data: no backfill. Campaigns already paused have no session; the application opens one on
  their first edit. downgrade() drops both tables (all recorded reasons, diffs and decisions are
  lost) and deletes the two new notification types.
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0037"
down_revision: str | None = "0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_TYPES = (
    "failed_send",
    "new_reply",
    "draft_needs_attention",
    "sla_reminder",
    "approval_requested",
    "override_requested",
    "override_decided",
)
NEW_TYPES = (*OLD_TYPES, "changes_submitted", "changes_decided")


def _in_list(column: str, values: Sequence[str]) -> str:
    """The CHECK expression limiting a column to the given values."""
    return f"{column} IN (" + ", ".join(repr(v) for v in values) + ")"


def _timestamps() -> list[sa.Column]:
    """created_at / updated_at, filled by core.clock.now() in the app like TimestampMixin."""
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def upgrade() -> None:
    """Create both tables with their constraints and widen the notification type CHECK."""
    op.create_table(
        "campaign_pause_sessions",
        sa.Column(
            "id",
            sa.Uuid(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            primary_key=True,
        ),
        sa.Column("campaign_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("pause_reason", sa.Text(), nullable=False),
        sa.Column("paused_by_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(10), server_default=sa.text("'open'"), nullable=False),
        sa.Column("overall_change_note", sa.Text(), nullable=True),
        sa.Column("submitted_by_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("admin_feedback", sa.Text(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["campaign_id"],
            ["campaigns.id"],
            name="fk_campaign_pause_sessions_campaign_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["paused_by_id"],
            ["users.id"],
            name="fk_campaign_pause_sessions_paused_by_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["submitted_by_id"],
            ["users.id"],
            name="fk_campaign_pause_sessions_submitted_by_id",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by_id"],
            ["users.id"],
            name="fk_campaign_pause_sessions_reviewed_by_id",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            _in_list("status", ("open", "submitted", "approved", "rejected", "no_changes")),
            name="ck_campaign_pause_sessions_status_valid",
        ),
    )
    op.create_index(
        "ix_campaign_pause_sessions_campaign_id", "campaign_pause_sessions", ["campaign_id"]
    )
    # One live session per campaign; closed ones may pile up.
    op.create_index(
        "uq_campaign_pause_sessions_live",
        "campaign_pause_sessions",
        ["campaign_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('open', 'submitted', 'rejected')"),
    )
    op.create_table(
        "campaign_pause_changes",
        sa.Column(
            "id",
            sa.Uuid(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            primary_key=True,
        ),
        sa.Column("session_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("draft_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("campaign_lead_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("person_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("lead_label", sa.String(512), nullable=False),
        sa.Column("step", sa.Integer(), nullable=True),
        sa.Column("baseline_json", postgresql.JSONB(), nullable=True),
        sa.Column("current_json", postgresql.JSONB(), nullable=True),
        sa.Column("removed_steps", postgresql.JSONB(), nullable=True),
        sa.Column("change_reason", sa.Text(), nullable=False),
        sa.Column("changed_by_id", sa.Uuid(as_uuid=True), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["campaign_pause_sessions.id"],
            name="fk_campaign_pause_changes_session_id",
            ondelete="CASCADE",
        ),
        # SET NULL: removing a lead deletes its drafts; the removal row keeps the readable label.
        sa.ForeignKeyConstraint(
            ["draft_id"],
            ["email_drafts.id"],
            name="fk_campaign_pause_changes_draft",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["changed_by_id"],
            ["users.id"],
            name="fk_campaign_pause_changes_changed_by",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            _in_list("kind", ("email_edit", "lead_removed")),
            name="ck_campaign_pause_changes_kind_valid",
        ),
    )
    op.create_index(
        "ix_campaign_pause_changes_session_id", "campaign_pause_changes", ["session_id"]
    )
    op.create_index(
        "uq_campaign_pause_changes_session_draft",
        "campaign_pause_changes",
        ["session_id", "draft_id"],
        unique=True,
        postgresql_where=sa.text("draft_id IS NOT NULL"),
    )
    op.drop_constraint("ck_notifications_type_valid", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_type_valid", "notifications", _in_list("type", NEW_TYPES)
    )


def downgrade() -> None:
    """Drop both tables (reasons, diffs and decisions are lost) and restore the old CHECK."""
    op.execute("DELETE FROM notifications WHERE type IN ('changes_submitted', 'changes_decided')")
    op.drop_constraint("ck_notifications_type_valid", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_type_valid", "notifications", _in_list("type", OLD_TYPES)
    )
    op.drop_table("campaign_pause_changes")
    op.drop_table("campaign_pause_sessions")
