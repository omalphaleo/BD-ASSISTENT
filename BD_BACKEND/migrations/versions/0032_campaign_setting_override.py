"""add the per-campaign sending-settings override columns and two notification types

Schema change: campaigns gets custom_settings_json (jsonb), setting_override_status (varchar),
setting_override_reason (text), setting_reviewed_by_id (FK users, SET NULL), setting_reviewed_at
(timestamptz) and setting_review_note (text), all NULL. Needed so a rep can ask for custom
sending limits and cadence for one campaign and an admin can approve them before launch (T-358);
NULL status means "global settings", so every existing campaign keeps working unchanged. The
notifications.type CHECK is widened with override_requested and override_decided (both fit the
existing VARCHAR(21)).

Risks:
- Locking: nullable columns without defaults are metadata-only; the CHECK constraints are added
  on columns that are all NULL, so validation scans quickly. The notifications CHECK is dropped
  and recreated (brief lock on a small table).
- Data: no backfill. downgrade() deletes override notifications and drops the columns, so any
  stored overrides, reasons and review notes are lost (campaigns fall back to global settings).
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_TYPES = (
    "failed_send",
    "new_reply",
    "draft_needs_attention",
    "sla_reminder",
    "approval_requested",
)
NEW_TYPES = (*OLD_TYPES, "override_requested", "override_decided")
OVERRIDE_STATUSES = ("pending_approval", "approved", "rejected")


def _in_list(column: str, values: Sequence[str]) -> str:
    """The CHECK expression limiting a column to the given values."""
    return f"{column} IN (" + ", ".join(repr(v) for v in values) + ")"


def upgrade() -> None:
    """Add the override columns and constraints, and widen the notification type CHECK."""
    op.add_column("campaigns", sa.Column("custom_settings_json", postgresql.JSONB(), nullable=True))
    op.add_column(
        "campaigns", sa.Column("setting_override_status", sa.String(length=16), nullable=True)
    )
    op.add_column("campaigns", sa.Column("setting_override_reason", sa.Text(), nullable=True))
    op.add_column(
        "campaigns", sa.Column("setting_reviewed_by_id", sa.Uuid(as_uuid=True), nullable=True)
    )
    op.add_column(
        "campaigns", sa.Column("setting_reviewed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("campaigns", sa.Column("setting_review_note", sa.Text(), nullable=True))
    # SET NULL keeps the decision if the admin row is ever removed.
    op.create_foreign_key(
        "fk_campaigns_setting_reviewed_by_id_users",
        "campaigns",
        "users",
        ["setting_reviewed_by_id"],
        ["id"],
        ondelete="SET NULL",
    )
    # NULL passes an IN check, so "no override" stays valid.
    op.create_check_constraint(
        "ck_campaigns_setting_override_status_valid",
        "campaigns",
        _in_list("setting_override_status", OVERRIDE_STATUSES),
    )
    # A status without settings (or settings without a status) can never be stored.
    op.create_check_constraint(
        "ck_campaigns_setting_override_pair",
        "campaigns",
        "(setting_override_status IS NULL) = (custom_settings_json IS NULL)",
    )
    op.drop_constraint("ck_notifications_type_valid", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_type_valid", "notifications", _in_list("type", NEW_TYPES)
    )


def downgrade() -> None:
    """Drop the columns (overrides, reasons and notes are lost) and restore the old CHECK."""
    op.execute("DELETE FROM notifications WHERE type IN ('override_requested', 'override_decided')")
    op.drop_constraint("ck_notifications_type_valid", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_type_valid", "notifications", _in_list("type", OLD_TYPES)
    )
    op.drop_constraint("ck_campaigns_setting_override_pair", "campaigns", type_="check")
    op.drop_constraint("ck_campaigns_setting_override_status_valid", "campaigns", type_="check")
    op.drop_constraint("fk_campaigns_setting_reviewed_by_id_users", "campaigns", type_="foreignkey")
    op.drop_column("campaigns", "setting_review_note")
    op.drop_column("campaigns", "setting_reviewed_at")
    op.drop_column("campaigns", "setting_reviewed_by_id")
    op.drop_column("campaigns", "setting_override_reason")
    op.drop_column("campaigns", "setting_override_status")
    op.drop_column("campaigns", "custom_settings_json")
