"""notifications: allow the campaign_auto_paused alert type

Adds one value to the ck_notifications_type_valid CHECK. Needed so the rep is told when the
runtime guard pauses a campaign, or a resume finds no free slot. The column is already wide enough.

Risks:
- Locking: recreating the CHECK takes a brief ACCESS EXCLUSIVE lock and scans the small
  notifications table once.
- Data loss: downgrade() deletes the alerts of the new type, because the old CHECK refuses them.
  Those alerts cannot be restored; the campaigns stay paused with their reason.
- Never edit this migration after it is applied.

Revision ID: 0051
Revises: 0050
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0051"
down_revision: str | None = "0050"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TYPE = "campaign_auto_paused"
OLD_TYPES = (
    "failed_send",
    "new_reply",
    "draft_needs_attention",
    "sla_reminder",
    "approval_requested",
    "override_requested",
    "override_decided",
    "changes_submitted",
    "changes_decided",
    "mailbox_pending_approval",
    "mailbox_decided",
    "mailbox_needs_reconnect",
    "unmatched_unsubscribe",
)


def _replace_type_check(values: Sequence[str]) -> None:
    """Drop and recreate the CHECK that limits notifications.type to the given values."""
    op.drop_constraint("ck_notifications_type_valid", "notifications", type_="check")
    allowed = ", ".join(repr(value) for value in values)
    op.create_check_constraint(
        "ck_notifications_type_valid", "notifications", f"type IN ({allowed})"
    )


def upgrade() -> None:
    """Allow the new alert type; existing rows are untouched."""
    _replace_type_check((*OLD_TYPES, NEW_TYPE))


def downgrade() -> None:
    """Delete the alerts of the new type (they would break the old CHECK), then restore it."""
    op.execute(f"DELETE FROM notifications WHERE type = '{NEW_TYPE}'")  # noqa: S608 - constant
    _replace_type_check(OLD_TYPES)
