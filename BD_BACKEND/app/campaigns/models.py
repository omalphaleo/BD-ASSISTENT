"""SQLAlchemy models for the campaigns module: campaigns, selected leads, sequences, drafts, checks.

Needed so M4 can store a rep's campaign, the leads picked for it with their eligibility result
(D-067), the three-email sequence drafted for each lead (D-090), each draft's AI-written
sections and edit history (Q-CONTENT-11) and the outcome of the nine automatic checks
(Q-CONTENT-09). Migration 0010 creates the same schema (0011 later adds the mailbox foreign
key, 0018 the two JSONB columns on email_sequences, 0022 the admin sign-off columns on
campaigns). campaigns.services and campaigns.drafting
read and write these tables (M4-B1, M4-B3). Fixed-value columns are VARCHAR plus a named
CHECK (not native enums), like the other modules.
"""

import enum
import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.content.models import EmailStructureStep
from app.core.model_helpers import TimestampMixin, enum_column, in_check, uuid_pk
from app.db import Base


class CampaignStatus(enum.StrEnum):
    """Lifecycle of a campaign. The value list is an [ASSUMPTION]: the docs name no values.

    Pausing needs an explicit resume and never resumes by itself (D-015).
    """

    DRAFT = "draft"  # created, leads chosen, nothing drafted yet
    GENERATING = "generating"  # sequences are being drafted (D-090)
    AWAITING_REVIEW = "awaiting_review"  # drafted; the rep reviews (shown as "In review", T-224)
    # At least one lead's approval request is open (T-224); the admin decides per lead.
    WAITING_FOR_APPROVAL = "waiting_for_approval"
    APPROVED = "approved"  # no lead waiting and at least one approved; M5 plans the approved leads
    RUNNING = "running"  # messages are being sent
    PAUSED = "paused"
    # A paused campaign whose unsent emails were edited: resume stays blocked until an admin
    # approves the changes (execution monitor).
    PENDING_ADMIN_APPROVAL = "pending_admin_approval"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class SettingOverrideStatus(enum.StrEnum):
    """Admin approval state of a campaign's custom sending settings (T-358).

    NULL on the campaign (not a value here) means the campaign uses the global settings.
    """

    PENDING_APPROVAL = "pending_approval"  # the rep asked; drafting continues, launching waits
    APPROVED = "approved"  # the only state in which custom_settings_json takes effect
    REJECTED = "rejected"  # the admin said no; the rep re-requests or reverts to defaults


class EligibilityResult(enum.StrEnum):
    """Whether a selected lead may be contacted, as decided when the campaign is created."""

    ELIGIBLE = "eligible"
    EXCLUDED = "excluded"


class SequenceStatus(enum.StrEnum):
    """State of one lead's three-email sequence in the review flow (ARCHITECTURE 6.1b)."""

    GENERATING = "generating"
    READY = "ready"
    NEEDS_ATTENTION = "needs_attention"  # validation failed twice (Q-CONTENT-09)
    # The rep asked the admin to approve this lead's emails (T-224); the admin decides per lead.
    WAITING_FOR_APPROVAL = "waiting_for_approval"
    APPROVED = "approved"
    REJECTED = "rejected"


class ApprovalRequestScope(enum.StrEnum):
    """How a waiting lead was asked about: by itself, or as part of the whole campaign (T-235)."""

    CAMPAIGN = "campaign"  # the rep requested every eligible lead at once
    LEAD = "lead"  # the rep requested this one lead


class DraftValidationStatus(enum.StrEnum):
    """Overall check outcome of one draft; pending until the validators have run."""

    PENDING = "pending"
    PASSED = "passed"
    WARNING = "warning"  # goes to review with the warning shown
    FAILED = "failed"  # regenerated once, then needs attention


class ValidatorCheck(enum.StrEnum):
    """The nine automatic checks every draft passes before review (Q-CONTENT-09), in order."""

    REQUIRED_SECTIONS = "required_sections"  # 1: sections present, fixed parts unchanged
    LENGTH_LIMITS = "length_limits"  # 2: word limits, subject at most 60 characters
    NO_PLACEHOLDERS = "no_placeholders"  # 3: no leftover "{...}" or "[Company]"
    LEAD_IDENTITY = "lead_identity"  # 4: first name and company match the lead
    SUPPORTED_CLAIMS = "supported_claims"  # 5: numbers and case-study claims have a source
    OFFERINGS_AND_BANNED_PHRASES = "offerings_and_banned_phrases"  # 6
    NO_LINKS_OR_ATTACHMENTS = "no_links_or_attachments"  # 7: in AI-written parts
    FORMATTING = "formatting"  # 8: no ALL-CAPS words, at most one "!"
    OPT_OUT_AND_ELIGIBILITY = "opt_out_and_eligibility"  # 9: re-checked at validation time


class CheckStatus(enum.StrEnum):
    """Result of a single automatic check."""

    PASSED = "passed"
    WARNING = "warning"
    FAILED = "failed"


class AttachmentScanStatus(enum.StrEnum):
    """Malware-scan state of a campaign attachment (T-218).

    No scanner exists yet, so every file is `not_scanned`. A scanner is REQUIRED before real
    sending is enabled (D-081); it will add values here through a new migration.
    """

    NOT_SCANNED = "not_scanned"


class Campaign(TimestampMixin, Base):
    """A rep's outreach campaign: its owner, mailbox, sequence timing and target date."""

    __tablename__ = "campaigns"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # Only the owner edits the campaign (permission matrix). RESTRICT: users are deactivated,
    # not deleted, so a campaign never silently loses its owner.
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_campaigns_owner_id_users"),
        nullable=False,
    )
    # The sending mailbox (the admin decides per campaign, default the rep's own, D-002, D-013).
    # SET NULL: the campaign survives if its mailbox row is removed. The foreign key was added
    # by migration 0011, when the mailboxes table (task B8) was created.
    mailbox_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("mailboxes.id", ondelete="SET NULL", name="fk_campaigns_mailbox_id_mailboxes"),
        nullable=True,
    )
    # Snapshot of the sequence timing taken at creation (D-082: follow-ups on business days 3
    # and 7), so a later admin settings change never alters a running campaign.
    sequence_config: Mapped[object] = mapped_column(JSONB, nullable=False)
    # The rep's wanted end date; the completion estimate warns when it cannot be met (D-083).
    target_completion_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[CampaignStatus] = mapped_column(
        enum_column(CampaignStatus),
        nullable=False,
        default=CampaignStatus.DRAFT,
        server_default=text("'draft'"),
    )
    # DEPRECATED since T-224 (migration 0026): approval is per lead now (email_sequences status
    # and approval columns). This sign-off and the two request columns below are no longer read
    # or written; a later contract migration drops them (expand-then-contract).
    drafts_approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # SET NULL keeps the sign-off if the admin row is ever removed (users are normally only
    # deactivated).
    drafts_approved_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "users.id", ondelete="SET NULL", name="fk_campaigns_drafts_approved_by_id_users"
        ),
        nullable=True,
    )
    # DEPRECATED since T-224 (see above): the campaign-level request and feedback of migration 0025.
    approval_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    approval_feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The 15-minute start slot the rep picked on Start or Resume (UTC); NULL means "start now".
    # Planning never queues the first email before it (outreach/start_slots.py).
    scheduled_start_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Per-campaign sending-settings override (T-358, migration 0033). The keys are the rep-facing
    # names (max_per_day, max_per_hour, max_people_per_company_per_day, send_window_start,
    # send_window_end, sequence_day_gaps); it only takes effect once the status is "approved".
    # none_as_null: clearing stores SQL NULL, not the JSON value null (the pair CHECK needs this).
    custom_settings_json: Mapped[dict[str, object] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    # NULL = global settings, no approval needed.
    setting_override_status: Mapped[SettingOverrideStatus | None] = mapped_column(
        enum_column(SettingOverrideStatus), nullable=True
    )
    # The rep's note for the admin.
    setting_override_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The admin's decision: who, when and (required on a rejection) why. SET NULL keeps the
    # decision if the admin row is ever removed (users are normally only deactivated).
    setting_reviewed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "users.id", ondelete="SET NULL", name="fk_campaigns_setting_reviewed_by_id_users"
        ),
        nullable=True,
    )
    setting_reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    setting_review_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        in_check("status", CampaignStatus, "ck_campaigns_status_valid"),
        # NULL passes an IN check, so "no override" stays valid.
        in_check(
            "setting_override_status",
            SettingOverrideStatus,
            "ck_campaigns_setting_override_status_valid",
        ),
        # A status without settings (or settings without a status) can never be stored.
        CheckConstraint(
            "(setting_override_status IS NULL) = (custom_settings_json IS NULL)",
            name="ck_campaigns_setting_override_pair",
        ),
        Index("ix_campaigns_owner_id", "owner_id"),
        Index("ix_campaigns_mailbox_id", "mailbox_id"),
        Index("ix_campaigns_status", "status"),
        Index("uq_campaigns_name_ci", func.lower(func.trim(name)), unique=True),
    )


class CampaignLead(TimestampMixin, Base):
    """A lead selected for a campaign, with the eligibility result recorded at selection."""

    __tablename__ = "campaign_leads"

    id: Mapped[uuid.UUID] = uuid_pk()
    campaign_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE", name="fk_campaign_leads_campaign_id"),
        nullable=False,
    )
    # CASCADE: erase-person removes the lead everywhere (D-099).
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("people.id", ondelete="CASCADE", name="fk_campaign_leads_person_id_people"),
        nullable=False,
    )
    eligibility_result: Mapped[EligibilityResult] = mapped_column(
        enum_column(EligibilityResult), nullable=False
    )
    # Machine-readable reason such as "opted_out" (D-065, D-066). A format check, not a value
    # list: the compliance eligibility service that defines the reasons is not built yet.
    exclusion_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)

    __table_args__ = (
        in_check("eligibility_result", EligibilityResult, "ck_campaign_leads_eligibility_valid"),
        CheckConstraint(
            "exclusion_reason IS NULL OR exclusion_reason ~ '^[a-z0-9_]+$'",
            name="ck_campaign_leads_exclusion_reason_format",
        ),
        # An excluded lead always says why; an eligible lead never has a reason.
        CheckConstraint(
            "(eligibility_result = 'excluded') = (exclusion_reason IS NOT NULL)",
            name="ck_campaign_leads_reason_matches_result",
        ),
        UniqueConstraint("campaign_id", "person_id", name="uq_campaign_leads_campaign_person"),
        Index("ix_campaign_leads_person_id", "person_id"),
    )


# Longest note a rep may attach to a special-approval request (T-247); mirrored by migration 0034.
MAX_APPROVAL_NOTE_CHARS = 500


class EmailSequence(TimestampMixin, Base):
    """The three-email sequence drafted for one campaign lead, reviewed as one unit (D-090)."""

    __tablename__ = "email_sequences"

    id: Mapped[uuid.UUID] = uuid_pk()
    # At most one sequence per campaign lead.
    campaign_lead_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(
            "campaign_leads.id", ondelete="CASCADE", name="fk_email_sequences_campaign_lead_id"
        ),
        nullable=False,
    )
    status: Mapped[SequenceStatus] = mapped_column(
        enum_column(SequenceStatus),
        nullable=False,
        default=SequenceStatus.GENERATING,
        server_default=text("'generating'"),
    )

    # Which voice, size and industry guidance the engine applied (a GuidanceSummary as JSON),
    # shown on the review screen (D-113). Added by migration 0018; NULL = not recorded.
    guidance: Mapped[object | None] = mapped_column(JSONB, nullable=True)
    # Ids of the approved knowledge items SUPPLIED to the draft (at most three; empty when none
    # fitted); an edited draft is
    # re-checked against exactly these (check 5). Added by migration 0018; NULL = not recorded.
    knowledge_item_ids: Mapped[object | None] = mapped_column(JSONB, nullable=True)
    # Ids of the supplied items the model reports it actually used (T-618, migration 0048): a
    # subset of knowledge_item_ids, an empty list when none was used. Shown on the review screen.
    used_knowledge_item_ids: Mapped[object] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    # Per-lead approval (migration 0026, T-224). `approval_requested_at` is set while the rep's
    # request is open (status waiting_for_approval); `approval_feedback` is the admin's reason
    # when the lead was sent back, shown to the rep until the next request or approval.
    approval_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    approval_feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    # How the open request was made (migration 0031, T-235): 'campaign' for a whole-campaign
    # request, 'lead' for a single lead. NULL whenever no request is open.
    approval_request_scope: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The rep's optional note for the admin, set with the request and cleared whenever the request
    # closes (approve, reject, cancel, send back, edit) (migration 0034, T-247). At most 500 chars.
    approval_request_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        in_check("status", SequenceStatus, "ck_email_sequences_status_valid"),
        in_check(
            "approval_request_scope",
            ApprovalRequestScope,
            "ck_email_sequences_approval_request_scope_valid",
        ),
        CheckConstraint(
            "approval_request_note IS NULL OR "
            f"char_length(approval_request_note) <= {MAX_APPROVAL_NOTE_CHARS}",
            name="ck_email_sequences_approval_request_note_length",
        ),
        UniqueConstraint("campaign_lead_id", name="uq_email_sequences_campaign_lead_id"),
        Index("ix_email_sequences_status", "status"),
    )


class EmailDraft(TimestampMixin, Base):
    """One email of a sequence: the AI-written sections, the assembled text and the edits."""

    __tablename__ = "email_drafts"

    id: Mapped[uuid.UUID] = uuid_pk()
    sequence_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("email_sequences.id", ondelete="CASCADE", name="fk_email_drafts_sequence_id"),
        nullable=False,
    )
    step: Mapped[EmailStructureStep] = mapped_column(
        enum_column(EmailStructureStep), nullable=False
    )
    # What the AI wrote per section, keyed by section name; reps edit only these (Q-CONTENT-11).
    ai_sections: Mapped[object] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    # The assembled email (fixed sections + AI sections); empty until drafted. The final HTML
    # with footer and unsubscribe link is built at send time (M5), not stored here.
    subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    validation_status: Mapped[DraftValidationStatus] = mapped_column(
        enum_column(DraftValidationStatus),
        nullable=False,
        default=DraftValidationStatus.PENDING,
        server_default=text("'pending'"),
    )
    # List of the rep's edits (who, when, what changed); empty until the first edit.
    edit_history: Mapped[object] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )

    __table_args__ = (
        in_check("step", EmailStructureStep, "ck_email_drafts_step_valid"),
        in_check("validation_status", DraftValidationStatus, "ck_email_drafts_validation_valid"),
        UniqueConstraint("sequence_id", "step", name="uq_email_drafts_sequence_id_step"),
    )


class ValidationResult(TimestampMixin, Base):
    """The outcome of one automatic check on one draft, shown in the review queue."""

    __tablename__ = "validation_results"

    id: Mapped[uuid.UUID] = uuid_pk()
    draft_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("email_drafts.id", ondelete="CASCADE", name="fk_validation_results_draft_id"),
        nullable=False,
    )
    check_id: Mapped[ValidatorCheck] = mapped_column(enum_column(ValidatorCheck), nullable=False)
    status: Mapped[CheckStatus] = mapped_column(enum_column(CheckStatus), nullable=False)
    # Human-readable explanation of a warning or failure; empty for a pass.
    message: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    # The flagged substrings behind the message, as a JSON list of
    # {field, start, end, matched_text, blocking}; the review screen highlights them (T-343).
    spans: Mapped[object] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    # Set when a rep or admin dismissed this failed, non-critical check (T-347). An ignored check
    # no longer blocks approval, but the lead stays flagged in the campaign list.
    ignored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ignored_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "users.id", ondelete="SET NULL", name="fk_validation_results_ignored_by_user_id"
        ),
        nullable=True,
    )

    __table_args__ = (
        in_check("check_id", ValidatorCheck, "ck_validation_results_check_id_valid"),
        in_check("status", CheckStatus, "ck_validation_results_status_valid"),
        # One current result per check; a re-check after an edit updates the row.
        UniqueConstraint("draft_id", "check_id", name="uq_validation_results_draft_id_check_id"),
    )


class CampaignAttachment(TimestampMixin, Base):
    """A file sent with the FIRST email of every lead in a campaign (migration 0023, T-218).

    The bytes live in file storage under `storage_key`; only metadata is stored here. The admin
    sign-off covers the file list: adding or removing a file clears the sign-off (see
    campaigns.attachments), and the sender re-checks `sha256` against the stored bytes.
    """

    __tablename__ = "campaign_attachments"

    id: Mapped[uuid.UUID] = uuid_pk()
    campaign_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE", name="fk_campaign_attachments_campaign_id"),
        nullable=False,
    )
    # The sanitised display name that the recipient sees as the attachment name.
    filename: Mapped[str] = mapped_column(String(120), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    # Server-generated random key (never derived from the file name).
    storage_key: Mapped[str] = mapped_column(String(80), nullable=False)
    scan_status: Mapped[AttachmentScanStatus] = mapped_column(
        enum_column(AttachmentScanStatus),
        nullable=False,
        default=AttachmentScanStatus.NOT_SCANNED,
        server_default=text("'not_scanned'"),
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "users.id", ondelete="SET NULL", name="fk_campaign_attachments_created_by_id_users"
        ),
        nullable=True,
    )

    __table_args__ = (
        in_check("scan_status", AttachmentScanStatus, "ck_campaign_attachments_scan_status_valid"),
        CheckConstraint("size_bytes > 0", name="ck_campaign_attachments_size_positive"),
        UniqueConstraint("storage_key", name="uq_campaign_attachments_storage_key"),
        Index("ix_campaign_attachments_campaign_id", "campaign_id"),
    )
