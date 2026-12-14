"""SQLAlchemy models for mid-campaign pause governance: pause sessions and per-item changes.

Needed so a pause carries its mandatory reason, every email edit and lead removal made while
paused is recorded with a baseline, a latest value and the rep's reason, and an admin decision
is stored beside them (T-253). outreach.pause_governance writes these tables; the admin review
screen reads them. Migration 0037 creates the same schema. Fixed-value columns are VARCHAR plus a
named CHECK (not native enums), like the other modules.
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.model_helpers import TimestampMixin, enum_column, in_check, uuid_pk
from app.db import Base


class PauseSessionStatus(enum.StrEnum):
    """Where one pause of a campaign stands in the resume governance flow (T-253)."""

    OPEN = "open"  # paused; edits and removals are being recorded
    SUBMITTED = "submitted"  # the rep sent the changes to an admin (campaign pending approval)
    APPROVED = "approved"  # an admin approved the changes
    REJECTED = "rejected"  # an admin sent it back; the rep may adjust and resubmit
    NO_CHANGES = "no_changes"  # resumed with nothing edited or removed


# A session in one of these states is the campaign's current one (at most one per campaign).
LIVE_SESSION_STATUSES = (
    PauseSessionStatus.OPEN,
    PauseSessionStatus.SUBMITTED,
    PauseSessionStatus.REJECTED,
)


class PauseChangeKind(enum.StrEnum):
    """The two kinds of change tracked while a campaign is paused (T-253)."""

    EMAIL_EDIT = "email_edit"  # AI-written section text of one unsent email
    LEAD_REMOVED = "lead_removed"  # a lead and its unsent emails taken out


class PauseChangeStatus(enum.StrEnum):
    """An admin's decision on one changed item (T-367)."""

    PENDING = "pending"  # not decided yet (also: edited again after a decision)
    APPROVED = "approved"
    REJECTED = "rejected"  # sent back with feedback; the rep fixes it and resubmits


class CampaignPauseSession(TimestampMixin, Base):
    """One pause of a campaign: why it was paused and the admin's decision on the changes."""

    __tablename__ = "campaign_pause_sessions"

    id: Mapped[uuid.UUID] = uuid_pk()
    campaign_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(
            "campaigns.id", ondelete="CASCADE", name="fk_campaign_pause_sessions_campaign_id"
        ),
        nullable=False,
    )
    # Mandatory when pausing (T-253); never empty.
    pause_reason: Mapped[str] = mapped_column(Text, nullable=False)
    paused_by_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_campaign_pause_sessions_paused_by_id"),
        nullable=False,
    )
    paused_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[PauseSessionStatus] = mapped_column(
        enum_column(PauseSessionStatus),
        nullable=False,
        default=PauseSessionStatus.OPEN,
        server_default=text("'open'"),
    )
    # Written when the changes are submitted for admin approval.
    overall_change_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "users.id", ondelete="SET NULL", name="fk_campaign_pause_sessions_submitted_by_id"
        ),
        nullable=True,
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The admin's decision; the feedback is mandatory on a rejection and optional on approval.
    reviewed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "users.id", ondelete="SET NULL", name="fk_campaign_pause_sessions_reviewed_by_id"
        ),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    admin_feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        in_check("status", PauseSessionStatus, "ck_campaign_pause_sessions_status_valid"),
        Index("ix_campaign_pause_sessions_campaign_id", "campaign_id"),
        # One live session per campaign: only closed ones (approved, no_changes) may pile up.
        Index(
            "uq_campaign_pause_sessions_live",
            "campaign_id",
            unique=True,
            postgresql_where=text("status IN ('open', 'submitted', 'rejected')"),
        ),
    )


class CampaignPauseChange(TimestampMixin, Base):
    """One changed item of a pause: an edited email or a removed lead, with the reason."""

    __tablename__ = "campaign_pause_changes"

    id: Mapped[uuid.UUID] = uuid_pk()
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(
            "campaign_pause_sessions.id",
            ondelete="CASCADE",
            name="fk_campaign_pause_changes_session_id",
        ),
        nullable=False,
    )
    kind: Mapped[PauseChangeKind] = mapped_column(enum_column(PauseChangeKind), nullable=False)
    # The edited draft; SET NULL because removing the lead deletes the draft (that row is dropped).
    draft_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("email_drafts.id", ondelete="SET NULL", name="fk_campaign_pause_changes_draft"),
        nullable=True,
    )
    # Plain ids (no foreign keys): they must outlive the deleted lead for the audit block.
    campaign_lead_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    person_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    # "Name, Company" frozen when the change was made, so a removal stays readable.
    lead_label: Mapped[str] = mapped_column(String(512), nullable=False)
    # 1 to 3 for an email edit; NULL for a removal (see removed_steps).
    step: Mapped[int | None] = mapped_column(nullable=True)
    # AI-section texts before the first edit of this pause, and now (email_edit only).
    baseline_json: Mapped[dict[str, str] | None] = mapped_column(JSONB, nullable=True)
    current_json: Mapped[dict[str, str] | None] = mapped_column(JSONB, nullable=True)
    # Steps whose unsent emails were deleted with the lead (lead_removed only).
    removed_steps: Mapped[list[int] | None] = mapped_column(JSONB, nullable=True)
    # Mandatory per item (T-253); a later edit of the same email replaces the earlier reason.
    change_reason: Mapped[str] = mapped_column(Text, nullable=False)
    changed_by_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_campaign_pause_changes_changed_by"),
        nullable=False,
    )
    # The admin's decision on this item (T-367). A new edit of the item resets it to pending.
    status: Mapped[PauseChangeStatus] = mapped_column(
        enum_column(PauseChangeStatus),
        nullable=False,
        default=PauseChangeStatus.PENDING,
        server_default=text("'pending'"),
    )
    # Mandatory when the item is rejected; optional on approval.
    admin_feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL", name="fk_campaign_pause_changes_reviewed_by"),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        in_check("kind", PauseChangeKind, "ck_campaign_pause_changes_kind_valid"),
        in_check("status", PauseChangeStatus, "ck_campaign_pause_changes_status_valid"),
        Index("ix_campaign_pause_changes_session_id", "session_id"),
        # One row per edited email per session; later edits update it.
        Index(
            "uq_campaign_pause_changes_session_draft",
            "session_id",
            "draft_id",
            unique=True,
            postgresql_where=text("draft_id IS NOT NULL"),
        ),
    )
