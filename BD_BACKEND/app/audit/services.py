"""Audit service: the AuditAction vocabulary and record(), which appends an audit row.

Needed so sensitive actions across the system use one validation boundary. record() only adds
and flushes, never commits: the caller's commit makes the audit row and action atomic.
"""

import logging
import uuid
from collections.abc import Mapping
from enum import StrEnum

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.audit.models import AuditLog


class AuditAction(StrEnum):
    """Allowed audit actions, written as "area.event"; extend this as milestones add actions."""

    LOGIN_SUCCEEDED = "auth.login_succeeded"
    LOGIN_FAILED = "auth.login_failed"
    LOGIN_THROTTLED = "auth.login_throttled"
    USER_CREATED = "user.created"
    USER_ROLE_CHANGED = "user.role_changed"
    USER_DISABLED = "user.disabled"
    USER_ENABLED = "user.enabled"
    USER_PASSWORD_CHANGED = "user.password_changed"  # A7: own change or first-login reset
    USER_UPDATED = "user.updated"  # A7: name change (role changes keep user.role_changed)
    USER_INVITE_RESENT = "user.invite_resent"  # A7: new temporary password issued by an admin
    USER_VIEW_ACCESS_GRANTED = "user.view_access_granted"  # T-220
    USER_VIEW_ACCESS_REVOKED = "user.view_access_revoked"  # T-220
    ADMIN_SEEDED = "user.admin_seeded"
    # M2 W1: imports (m2.md section 17; added once in M2-0 so the enum is not edited again).
    IMPORT_FILE_UPLOADED = "import.file_uploaded"
    IMPORT_DUPLICATE_FILE_OVERRIDDEN = "import.duplicate_file_overridden"  # D-109
    IMPORT_MAPPING_CHANGED = "import.mapping_changed"
    IMPORT_STARTED = "import.started"
    IMPORT_FINISHED = "import.finished"
    IMPORT_FAILED = "import.failed"
    IMPORT_OWNER_ASSIGNED = "import.owner_assigned"  # D-075
    IMPORT_REPORT_DOWNLOADED = "import.report_downloaded"  # D-111
    IMPORT_DATA_CLEARED = "import.data_cleared"
    SOURCE_PROFILE_CREATED = "source_profile.created"
    SOURCE_PROFILE_UPDATED = "source_profile.updated"
    # M2 W2: data quality and resolution.
    QUARANTINE_FIXED = "quarantine.fixed"
    QUARANTINE_RELEASED = "quarantine.released"
    QUARANTINE_DISCARDED = "quarantine.discarded"
    DUPLICATE_MERGED = "duplicate.merged"
    DUPLICATE_MARKED_DISTINCT = "duplicate.marked_distinct"  # "not a duplicate"
    DUPLICATE_AUTO_MERGED_ON_BOUNCE = "duplicate.auto_merged_on_bounce"  # T-354
    REFERENCE_MAPPING_CHANGED = "mapping.reference_changed"  # industry and state, D-076
    # M3 (m3.md section 17; added once in M3-0 so the enum is not edited again).
    OPT_OUT_ADDED = "opt_out.added"
    OPT_OUT_REMOVED = "opt_out.removed"
    PERSON_ERASED = "person.erased"  # D-099
    LEAD_OWNER_ASSIGNED = "lead.owner_assigned"  # D-075
    LEAD_FLAG_SET = "lead.flag_set"  # D-101
    LEAD_FLAG_CLEARED = "lead.flag_cleared"
    LEAD_NOTE_ADDED = "lead.note_added"
    SEGMENT_CREATED = "segment.created"
    SEGMENT_UPDATED = "segment.updated"
    SEGMENT_DELETED = "segment.deleted"
    EXPORT_LEADS_DOWNLOADED = "export.leads_downloaded"  # D-087
    SEARCH_NL_INTERPRETED = "search.nl_interpreted"
    # M4 (m4.md section 18.4; added once in M4-0 so the enum is not edited again). Audit holds ids,
    # counts and kinds only, never email text, lead details or prompts.
    KB_ITEM_CREATED = "kb_item.created"
    KB_ITEM_UPDATED = "kb_item.updated"
    KB_ITEM_APPROVED = "kb_item.approved"
    KB_ITEM_RETIRED = "kb_item.retired"
    # Company knowledge sources and proof-point candidates (T-607). Ids, counts and statuses
    # only: never document text, file contents or candidate wording.
    KB_SOURCE_CREATED = "kb_source.created"
    KB_SOURCE_RETIRED = "kb_source.retired"
    KB_SOURCE_RESYNCED = "kb_source.resynced"
    KB_SOURCE_DELETED = "kb_source.deleted"  # T-616: permanent delete; ids and counts only
    KB_CANDIDATE_APPROVED = "kb_candidate.approved"
    KB_CANDIDATE_REJECTED = "kb_candidate.rejected"
    KB_CANDIDATE_RESCUED = "kb_candidate.rescued"
    # Voice, profile, structure and banned-phrase changes share these two; the kind goes in the
    # summary.
    CONTENT_CONFIG_UPDATED = "content_config.updated"
    CONTENT_CONFIG_RESTORED = "content_config.restored"
    CAMPAIGN_CREATED = "campaign.created"
    CAMPAIGN_LEADS_ADDED = "campaign.leads_added"  # T-459, T-202: leads added to a campaign
    SEQUENCE_EDITED = "sequence.edited"
    SEQUENCE_REGENERATED = "sequence.regenerated"
    CHECK_IGNORED = "sequence.check_ignored"  # T-347
    CHECK_RESTORED = "sequence.check_restored"  # T-347
    SEQUENCE_APPROVED = "sequence.approved"  # D-091
    SEQUENCE_REJECTED = "sequence.rejected"
    SEQUENCE_APPROVAL_UNDONE = "sequence.approval_undone"
    SEQUENCE_REJECTION_UNDONE = "sequence.rejection_undone"  # T-351
    SEQUENCE_BULK_APPROVED = "sequence.bulk_approved"  # D-091
    CAMPAIGN_ATTACHMENT_ADDED = "campaign.attachment_added"  # T-218
    CAMPAIGN_ATTACHMENT_REMOVED = "campaign.attachment_removed"  # T-218
    CAMPAIGN_DRAFTS_APPROVED = "campaign.drafts_approved"  # admin sign-off (T-211)
    CAMPAIGN_DRAFTS_SIGNOFF_CLEARED = "campaign.drafts_signoff_cleared"  # edit or regenerate
    # Per-lead approval (T-224): one event per lead, object_type "email_sequence".
    SEQUENCE_APPROVAL_REQUESTED = "sequence.approval_requested"  # rep asks the admin
    SEQUENCE_CHANGES_REQUESTED = "sequence.changes_requested"  # admin sends the lead back
    SEQUENCE_APPROVAL_CLEARED = "sequence.approval_cleared"  # an edit took the approval away
    # M5 (m5.md section 7; added once in M5-A0). Ids, counts, kinds and versions only: never
    # recipient addresses or email text. Per-message sends are not audited (send_attempts,
    # outbox_messages and touches are their record).
    CAMPAIGN_STARTED = "campaign.started"
    CAMPAIGN_PAUSED = "campaign.paused"
    CAMPAIGN_RESUMED = "campaign.resumed"  # explicit resume only (D-015)
    # Execution monitor: an unsent email edited while paused, and the admin sign-off that
    # unlocks resume. Ids, step and field names only, never email text.
    CAMPAIGN_MESSAGE_EDITED = "campaign.message_edited"
    CAMPAIGN_CHANGES_APPROVED = "campaign.changes_approved"
    # Pause governance (T-253): ids, counts and lengths only, never the reasons or email text.
    CAMPAIGN_CHANGES_SUBMITTED = "campaign.changes_submitted"
    CAMPAIGN_CHANGES_REJECTED = "campaign.changes_rejected"
    # One changed item decided on its own (T-367); ids and counts only.
    CAMPAIGN_CHANGE_ITEM_APPROVED = "campaign.change_item_approved"
    CAMPAIGN_CHANGE_ITEM_REJECTED = "campaign.change_item_rejected"
    # An admin approved and finalized their own pause edits in one step (T-368); ids/counts only.
    CAMPAIGN_CHANGES_SELF_APPROVED = "campaign.changes_self_approved"
    # A lead whose emails were all still unsent was removed from a running or paused campaign.
    # Ids and counts only: the campaign id is the object, the person id and email count go in
    # the summary, never a name or address.
    CAMPAIGN_LEAD_REMOVED = "campaign.lead_removed"
    SETTINGS_SENDING_LIMITS_UPDATED = "settings.sending_limits_updated"  # D-083
    MAILBOX_CREATED = "mailbox.created"
    MAILBOX_UPDATED = "mailbox.updated"  # also activate, deactivate and owner change
    # Microsoft connection and Mailbox Approval Gate (M7, T-470). Ids and status only: never an
    # address, token, authorization code or state value.
    MAILBOX_CONNECTED = "mailbox.connected"
    MAILBOX_APPROVED = "mailbox.approved"
    MAILBOX_REJECTED = "mailbox.rejected"
    MAILBOX_REVOKED = "mailbox.revoked"
    MAILBOX_DISCONNECTED = "mailbox.disconnected"
    # The owner chose which of their mailboxes is primary (T-578). Ids only.
    MAILBOX_PRIMARY_SET = "mailbox.primary_set"
    MAILBOX_TOKEN_REFRESH_FAILED = "mailbox.token_refresh_failed"
    # A rep picked which of their own mailboxes sends a campaign. Ids only, never addresses.
    CAMPAIGN_MAILBOX_ASSIGNED = "campaign.mailbox_assigned"
    # Per-campaign sending-settings override (T-358). The summary lists the overridden keys and
    # the global values only: never lead data or the rep's free-text reason.
    CAMPAIGN_SETTINGS_OVERRIDE_REQUESTED = "campaign.settings_override_requested"
    CAMPAIGN_SETTINGS_OVERRIDE_CLEARED = "campaign.settings_override_cleared"
    CAMPAIGN_SETTINGS_OVERRIDE_APPROVED = "campaign.settings_override_approved"
    CAMPAIGN_SETTINGS_OVERRIDE_REJECTED = "campaign.settings_override_rejected"
    TEST_RECIPIENTS_UPDATED = "test_recipients.updated"  # D-081
    CLOCK_OFFSET_CHANGED = "clock.offset_changed"
    EXPORT_CAMPAIGN_RESULTS_DOWNLOADED = "export.campaign_results_downloaded"  # D-087
    # M6 (m6.md, M6-A0 decision 3; added once so the enum is not edited again). Ids, counts and
    # kinds only: never reply text or addresses. A reply-driven opt-out reuses opt_out.added
    # with the source in the summary.
    REPLY_HANDLED = "reply.handled"  # the rep answered in Outlook and marked it done (D-105)
    REPLY_RELABELED = "reply.relabeled"  # a rep labelled an unclear or unclassified reply
    REPLY_SIMULATED = "reply.simulated"  # a fake reply injected under the mock sender
    REPLY_SEQUENCE_STOPPED = "reply.sequence_stopped"  # a reply or bounce cancelled later steps
    SETTINGS_REPLY_UPDATED = "settings.reply_updated"  # confidence threshold changed (D-094)
    # Campaign activity timeline (T-537). All of these use object_type "campaign" and the campaign
    # id as object_id, and are written with record_best_effort(), so they can never fail the
    # action they describe. Summaries hold ids, counts and codes only.
    CAMPAIGN_SUBMITTED = "campaign.submitted"  # the rep started drafting (campaign: generating)
    CAMPAIGN_DRAFTING_RETRIED = "campaign.drafting_retried"  # the owner re-queued draft jobs
    CAMPAIGN_SEQUENCE_DRAFTED = "campaign.sequence_drafted"  # one lead's three emails were written
    CAMPAIGN_DRAFTING_FINISHED = "campaign.drafting_finished"  # no sequence left generating
    CAMPAIGN_COMPLETED = "campaign.completed"  # the last open email was sent or cancelled
    # The send-time compliance recheck stopped a lead (reason code only).
    CAMPAIGN_LEAD_SKIPPED = "campaign.lead_skipped"


# Lower-case names that must never appear as a summary key: secrets do not belong in a
# permanent, append-only log.
FORBIDDEN_SUMMARY_KEYS = frozenset(
    {"password", "password_hash", "token", "token_hash", "session_token"}
)


def _find_forbidden_key(value: object) -> str | None:
    """Return the first forbidden key found in value (dicts and lists, any depth), or None."""
    if isinstance(value, Mapping):
        for key, nested in value.items():
            if str(key).lower() in FORBIDDEN_SUMMARY_KEYS:
                return str(key)
            found = _find_forbidden_key(nested)
            if found is not None:
                return found
    elif isinstance(value, list | tuple):
        for item in value:
            found = _find_forbidden_key(item)
            if found is not None:
                return found
    return None


def record(
    db: Session,
    *,
    action: AuditAction,
    actor_user_id: uuid.UUID | None = None,
    object_type: str | None = None,
    object_id: str | None = None,
    summary: Mapping[str, object] | None = None,
    ip_address: str | None = None,
) -> AuditLog:
    """Add one audit row to the session and flush it; the caller commits.

    Args:
        db: Session of the caller's transaction.
        action: What happened. A plain string is accepted only if it equals an AuditAction value.
        actor_user_id: The acting user, or None when there is none (e.g. unknown email).
        object_type: Kind of object acted on, if any.
        object_id: Identifier of that object as text, if any.
        summary: Before/after summary, stored as JSON. Values must be JSON-serializable
            (str, int, float, bool, None, list, dict); otherwise the flush fails and the
            caller's transaction is rolled back.
        ip_address: Client IP address as text.

    Returns:
        The flushed AuditLog row (id and occurred_at are set).

    Raises:
        ValueError: If action is not a valid AuditAction value, or if summary contains a
            forbidden key (password, password_hash, token, token_hash, session_token;
            case-insensitive) at any nesting level. Nothing is added in either case.
    """
    # Enforce the vocabulary at runtime: type hints alone would let a typo be stored forever.
    action = AuditAction(action)
    forbidden = _find_forbidden_key(summary)
    if forbidden is not None:
        raise ValueError(f"audit summary must not contain the key {forbidden!r}")
    entry = AuditLog(
        action=action.value,
        actor_user_id=actor_user_id,
        object_type=object_type,
        object_id=object_id,
        summary=dict(summary) if summary is not None else None,
        ip_address=ip_address,
    )
    db.add(entry)
    # flush (not commit): assigns id and occurred_at while the caller keeps the transaction.
    db.flush()
    return entry


logger = logging.getLogger(__name__)


def record_best_effort(
    db: Session,
    *,
    action: AuditAction,
    actor_user_id: uuid.UUID | None = None,
    object_type: str | None = None,
    object_id: str | None = None,
    summary: Mapping[str, object] | None = None,
    ip_address: str | None = None,
) -> AuditLog | None:
    """Like record(), but a failed write is logged and swallowed, never raised to the caller.

    Needed for the campaign activity timeline (T-537): those events describe an action (drafting,
    sending, completing a campaign) that must succeed even if its history row cannot be written.
    The write runs inside a SAVEPOINT, so a failure rolls back only the audit row and leaves the
    caller's transaction (and the action it records) intact. Sensitive actions that must be
    atomic with their audit row keep using record().

    Returns:
        The flushed AuditLog row, or None when the write failed (the reason is logged without any
        summary content).
    """
    try:
        with db.begin_nested():
            return record(
                db,
                action=action,
                actor_user_id=actor_user_id,
                object_type=object_type,
                object_id=object_id,
                summary=summary,
                ip_address=ip_address,
            )
    except (SQLAlchemyError, ValueError) as error:
        logger.warning("audit_best_effort_failed action=%s error=%s", action, type(error).__name__)
        return None
