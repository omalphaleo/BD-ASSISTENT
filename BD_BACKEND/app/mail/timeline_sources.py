"""Event sources of the campaign activity timeline: audit rows and rows derived at read time.

Needed so the timeline shows everything that happened to a campaign without a new table or an
extra write per email: recorded events come from `audit_log` (campaign and sequence objects),
per-email, reply and bounce events are derived from `outreach_messages`, `send_attempts`,
`reply_classifications` and `bounce_records`, and older campaigns get a flagged backfill built
from existing timestamps (T-537). Lives in `mail` because replies and bounces are `mail` tables
and `mail` may import `outreach`, `campaigns` and `audit`. Details hold ids, counts, step names,
reasons and reviewer feedback only; never an address or a body.
T-669: approval rows are the one place with names: a single-lead action names the lead and the
actor, and a whole-campaign request or approval (one shared `action_id` in the audit summary) is
one row with the number of leads. Grouping happens in SQL, before paging.
"""

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

from sqlalchemy import ColumnElement, Select, String, and_, case, cast, func, or_, select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.services import AuditAction
from app.campaigns.models import (
    Campaign,
    CampaignLead,
    CampaignStatus,
    EmailDraft,
    EmailSequence,
    SequenceStatus,
)
from app.content.models import EmailStructureStep
from app.core.models import User
from app.leads.models import Person
from app.mail.models import (
    BounceKind,
    BounceRecord,
    InboundMessage,
    MailThread,
    ReplyCategory,
    ReplyClassification,
)
from app.mail.timeline_schemas import TimelineGroup
from app.outreach.models import OutreachMessage, OutreachMessageStatus, SendAttempt

STEP_LABELS: Final = {
    EmailStructureStep.FIRST_EMAIL.value: "First email",
    EmailStructureStep.FOLLOW_UP_1.value: "Follow-up 1",
    EmailStructureStep.FOLLOW_UP_2.value: "Follow-up 2",
}


@dataclass(frozen=True)
class Event:
    """One timeline row before it is turned into a response entry."""

    id: str
    at: datetime
    group: TimelineGroup
    kind: str
    title: str
    actor_name: str | None = None
    actor_email: str | None = None
    details: dict[str, object] = field(default_factory=dict)
    backfilled: bool = False


@dataclass(frozen=True)
class AuditRule:
    """How one audit action becomes a timeline row: group, kind, title and the details to keep."""

    group: TimelineGroup
    kind: str
    title: Callable[[Mapping[str, object]], str]
    keys: tuple[str, ...] = ()


def _fixed(text: str) -> Callable[[Mapping[str, object]], str]:
    """A title that does not depend on the audit summary."""
    return lambda _summary: text


def _count(summary: Mapping[str, object], key: str) -> int:
    """An integer from the summary, 0 when missing or not a number."""
    value = summary.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _plural(number: int, word: str) -> str:
    """'1 email' / '3 emails'."""
    return f"{number} {word}" if number == 1 else f"{number} {word}s"


def _created_title(summary: Mapping[str, object]) -> str:
    """Title of campaign.created: lead and eligible counts."""
    return (
        f"Campaign created with {_plural(_count(summary, 'lead_count'), 'lead')} "
        f"({_count(summary, 'eligible_count')} eligible)"
    )


def _leads_added_title(summary: Mapping[str, object]) -> str:
    ids = summary.get("added_person_ids")
    added = len(ids) if isinstance(ids, list) else 0
    skipped = _count(summary, "skipped_count")
    return f"{_plural(added, 'lead')} added" + (f", {skipped} skipped" if skipped else "")


def _drafted_title(summary: Mapping[str, object]) -> str:
    failed = _count(summary, "failed_checks")
    warnings = _count(summary, "warning_checks")
    if summary.get("status") == SequenceStatus.NEEDS_ATTENTION.value:
        return f"Drafting finished for a lead: needs attention ({failed} failed checks)"
    return (
        "First email, follow-up 1 and follow-up 2 drafted for a lead "
        f"({failed} failed, {warnings} warning checks)"
    )


def _started_title(summary: Mapping[str, object]) -> str:
    return f"Campaign started: {_plural(_count(summary, 'created_messages'), 'email')} queued"


def _approval_requested_title(summary: Mapping[str, object]) -> str:
    scope = "the whole campaign" if summary.get("scope") == "campaign" else "one lead"
    return f"Approval requested for {scope}"


def _changes_requested_title(summary: Mapping[str, object]) -> str:
    return "Sent back by the reviewer with feedback"


_S = TimelineGroup
# Every audit action the timeline shows. Actions not listed here stay out (other modules).
AUDIT_RULES: Final[dict[str, AuditRule]] = {
    AuditAction.CAMPAIGN_CREATED: AuditRule(
        _S.SETUP, "campaign_created", _created_title, ("source", "lead_count", "eligible_count")
    ),
    AuditAction.CAMPAIGN_LEADS_ADDED: AuditRule(
        _S.SETUP, "leads_added", _leads_added_title, ("added_person_ids", "skipped_count")
    ),
    AuditAction.CAMPAIGN_LEAD_REMOVED: AuditRule(
        _S.SETUP,
        "lead_removed",
        lambda s: f"Lead removed with {_plural(_count(s, 'removed_messages'), 'unsent email')}",
        ("removed_messages",),
    ),
    AuditAction.CAMPAIGN_MAILBOX_ASSIGNED: AuditRule(
        _S.SETUP, "mailbox_assigned", _fixed("Mailbox assigned"), ("mailbox_id",)
    ),
    AuditAction.CAMPAIGN_ATTACHMENT_ADDED: AuditRule(
        _S.SETUP, "attachment_added", _fixed("Attachment added")
    ),
    AuditAction.CAMPAIGN_ATTACHMENT_REMOVED: AuditRule(
        _S.SETUP, "attachment_removed", _fixed("Attachment removed")
    ),
    AuditAction.CAMPAIGN_SUBMITTED: AuditRule(
        _S.DRAFTING, "drafting_started", _fixed("Drafting started"), ("eligible_count", "sequences")
    ),
    AuditAction.CAMPAIGN_DRAFTING_RETRIED: AuditRule(
        _S.DRAFTING, "drafting_retried", _fixed("Drafting retried"), ("sequences",)
    ),
    AuditAction.CAMPAIGN_SEQUENCE_DRAFTED: AuditRule(
        _S.DRAFTING,
        "lead_drafted",
        _drafted_title,
        ("sequence_id", "person_id", "status", "emails", "failed_checks", "warning_checks"),
    ),
    AuditAction.CAMPAIGN_DRAFTING_FINISHED: AuditRule(
        _S.DRAFTING, "submitted_for_review", _fixed("Drafting finished: submitted for review")
    ),
    AuditAction.SEQUENCE_REGENERATED: AuditRule(
        _S.DRAFTING, "draft_regenerated", _fixed("Emails of a lead regenerated"), ("has_feedback",)
    ),
    AuditAction.SEQUENCE_EDITED: AuditRule(
        _S.DRAFTING,
        "draft_edited",
        _fixed("A draft was edited"),
        ("step", "sections_changed", "validation_status"),
    ),
    AuditAction.CAMPAIGN_MESSAGE_EDITED: AuditRule(
        _S.DRAFTING, "email_edited", _fixed("A queued email was edited"), ("fields",)
    ),
    AuditAction.SEQUENCE_APPROVAL_REQUESTED: AuditRule(
        _S.APPROVALS, "approval_requested", _approval_requested_title, ("scope", "has_note")
    ),
    AuditAction.SEQUENCE_APPROVED: AuditRule(
        _S.APPROVALS, "approved", _fixed("A lead's emails were approved"), ("self_approved",)
    ),
    AuditAction.SEQUENCE_BULK_APPROVED: AuditRule(
        _S.APPROVALS, "bulk_approved", _fixed("Several leads were approved at once")
    ),
    AuditAction.SEQUENCE_CHANGES_REQUESTED: AuditRule(
        _S.APPROVALS,
        "changes_requested",
        _changes_requested_title,
        ("feedback", "feedback_length"),
    ),
    AuditAction.SEQUENCE_REJECTED: AuditRule(
        _S.APPROVALS, "rejected", _fixed("A lead was rejected: nothing will be sent")
    ),
    AuditAction.SEQUENCE_APPROVAL_UNDONE: AuditRule(
        _S.APPROVALS, "approval_withdrawn", _fixed("An approval was withdrawn")
    ),
    AuditAction.SEQUENCE_APPROVAL_CLEARED: AuditRule(
        _S.APPROVALS, "approval_withdrawn", _fixed("An approval was cleared by an edit")
    ),
    AuditAction.SEQUENCE_REJECTION_UNDONE: AuditRule(
        _S.APPROVALS, "rejection_undone", _fixed("A rejection was taken back")
    ),
    AuditAction.CAMPAIGN_DRAFTS_APPROVED: AuditRule(
        _S.APPROVALS, "campaign_approved", _fixed("Campaign drafts approved by an admin")
    ),
    AuditAction.CAMPAIGN_DRAFTS_SIGNOFF_CLEARED: AuditRule(
        _S.APPROVALS, "approval_withdrawn", _fixed("The admin sign-off was cleared")
    ),
    AuditAction.CAMPAIGN_CHANGES_SUBMITTED: AuditRule(
        _S.APPROVALS,
        "admin_approval_requested",
        lambda s: f"{_plural(_count(s, 'changes'), 'change')} sent for admin approval",
        ("changes",),
    ),
    AuditAction.CAMPAIGN_CHANGES_APPROVED: AuditRule(
        _S.APPROVALS, "admin_approved", _fixed("Changes approved by an admin")
    ),
    AuditAction.CAMPAIGN_CHANGES_SELF_APPROVED: AuditRule(
        _S.APPROVALS, "admin_approved", _fixed("Changes approved by the admin who made them")
    ),
    AuditAction.CAMPAIGN_CHANGES_REJECTED: AuditRule(
        _S.APPROVALS, "admin_rejected", _fixed("Changes sent back by an admin")
    ),
    AuditAction.CAMPAIGN_CHANGE_ITEM_APPROVED: AuditRule(
        _S.APPROVALS, "admin_approved", _fixed("One changed item approved")
    ),
    AuditAction.CAMPAIGN_CHANGE_ITEM_REJECTED: AuditRule(
        _S.APPROVALS, "admin_rejected", _fixed("One changed item rejected")
    ),
    AuditAction.CAMPAIGN_SETTINGS_OVERRIDE_REQUESTED: AuditRule(
        _S.APPROVALS,
        "settings_override_requested",
        _fixed("Special sending settings requested"),
        ("changed_keys",),
    ),
    AuditAction.CAMPAIGN_SETTINGS_OVERRIDE_CLEARED: AuditRule(
        _S.APPROVALS, "settings_override_cleared", _fixed("Special sending settings removed")
    ),
    AuditAction.CAMPAIGN_SETTINGS_OVERRIDE_APPROVED: AuditRule(
        _S.APPROVALS, "settings_override_approved", _fixed("Special sending settings approved")
    ),
    AuditAction.CAMPAIGN_SETTINGS_OVERRIDE_REJECTED: AuditRule(
        _S.APPROVALS, "settings_override_rejected", _fixed("Special sending settings rejected")
    ),
    AuditAction.CAMPAIGN_STARTED: AuditRule(
        _S.SENDING,
        "campaign_started",
        _started_title,
        ("planned_leads", "created_messages", "skipped", "scheduled_start_at"),
    ),
    AuditAction.CAMPAIGN_PAUSED: AuditRule(
        _S.SENDING,
        "campaign_paused",
        lambda s: f"Campaign paused: {_plural(_count(s, 'held_messages'), 'email')} held",
        ("held_messages",),
    ),
    AuditAction.CAMPAIGN_RESUMED: AuditRule(
        _S.SENDING,
        "campaign_resumed",
        lambda s: f"Campaign resumed: {_plural(_count(s, 'resumed_messages'), 'email')} resumed",
        ("resumed_messages",),
    ),
    AuditAction.CAMPAIGN_COMPLETED: AuditRule(
        _S.SENDING, "campaign_completed", _fixed("Campaign completed: nothing is left to send")
    ),
    AuditAction.CAMPAIGN_LEAD_SKIPPED: AuditRule(
        _S.SENDING,
        "lead_skipped",
        _fixed("A lead was skipped by the compliance check"),
        ("person_id", "step", "reason"),
    ),
}
# Audit kinds that mean "the live record exists", so the backfill must not repeat them.
BACKFILL_COVERED_BY: Final = {
    "campaign_created": AuditAction.CAMPAIGN_CREATED,
    "drafting_started": AuditAction.CAMPAIGN_SUBMITTED,
    "lead_drafted": AuditAction.CAMPAIGN_SEQUENCE_DRAFTED,
    "campaign_approved": AuditAction.CAMPAIGN_DRAFTS_APPROVED,
    "campaign_started": AuditAction.CAMPAIGN_STARTED,
    "campaign_completed": AuditAction.CAMPAIGN_COMPLETED,
}


# T-669: the sentences of per-lead approval actions. `{lead}` and `{actor}` are names.
_LEAD_TITLES: Final[dict[str, str]] = {
    AuditAction.SEQUENCE_APPROVAL_REQUESTED: "Approval requested for {lead} by {actor}",
    AuditAction.SEQUENCE_APPROVED: "{lead}'s emails were approved by {actor}",
    AuditAction.SEQUENCE_CHANGES_REQUESTED: (
        "{lead}'s emails were sent back with feedback by {actor}"
    ),
    AuditAction.SEQUENCE_REJECTED: "{lead} was rejected by {actor}: nothing will be sent",
    AuditAction.SEQUENCE_APPROVAL_UNDONE: "{lead}'s approval was withdrawn by {actor}",
    AuditAction.SEQUENCE_APPROVAL_CLEARED: "{lead}'s approval was cleared by {actor}'s edit",
    AuditAction.SEQUENCE_REJECTION_UNDONE: "{lead}'s rejection was taken back by {actor}",
}
# The two actions one click can apply to the whole campaign, shown once.
_CAMPAIGN_TITLES: Final[dict[str, str]] = {
    AuditAction.SEQUENCE_APPROVAL_REQUESTED: (
        "Approval requested for the whole campaign by {actor} ({leads})"
    ),
    AuditAction.SEQUENCE_APPROVED: "Whole campaign approved by {actor} ({leads})",
}
UNKNOWN_LEAD: Final = "A lead"
UNKNOWN_ACTOR: Final = "a user"


def _group_key() -> ColumnElement[str]:
    """What makes one timeline row: the action id of a whole-campaign action, else the row."""
    return case(
        (
            and_(
                AuditLog.action.in_([action.value for action in _CAMPAIGN_TITLES]),
                AuditLog.summary["scope"].astext == "campaign",
                AuditLog.summary["action_id"].astext.is_not(None),
            ),
            AuditLog.summary["action_id"].astext,
        ),
        else_=cast(AuditLog.id, String),
    )


def _action_id(entry: AuditLog) -> str | None:
    """The shared id of a whole-campaign row; None for every other row, old ones included."""
    summary = entry.summary or {}
    if entry.action not in _CAMPAIGN_TITLES or summary.get("scope") != "campaign":
        return None
    value = summary.get("action_id")
    return value if isinstance(value, str) else None


def _lead_counts(db: Session, action_ids: list[str]) -> dict[str, int]:
    """Leads per whole-campaign action, including leads removed from the campaign since."""
    if not action_ids:
        return {}
    rows = (
        select(AuditLog.summary["action_id"].astext.label("action_id"))
        .where(
            AuditLog.action.in_([action.value for action in _CAMPAIGN_TITLES]),
            AuditLog.summary["action_id"].astext.in_(action_ids),
        )
        .subquery()
    )
    return dict(
        db.execute(select(rows.c.action_id, func.count()).group_by(rows.c.action_id)).all()
    )


def _shown_name(name: str | None, fallback: str) -> str:
    """The name, or the fallback when it is missing or looks like an email address."""
    cleaned = (name or "").strip()
    return cleaned if cleaned and "@" not in cleaned else fallback


def _lead_names(db: Session, sequence_ids: list[str]) -> dict[str, str]:
    """Sequence id -> the lead's name, for all rows of a page in one query."""
    if not sequence_ids:
        return {}
    rows = db.execute(
        select(EmailSequence.id, Person.first_name, Person.last_name)
        .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
        .join(Person, Person.id == CampaignLead.person_id)
        .where(EmailSequence.id.in_([uuid.UUID(value) for value in sequence_ids]))
    )
    return {
        str(sequence_id): _shown_name(f"{first or ''} {last or ''}", UNKNOWN_LEAD)
        for sequence_id, first, last in rows
    }


def _actions_for(group: TimelineGroup) -> list[str]:
    """The audit actions that belong to a filter tab (all of them for `all`)."""
    return [
        action.value
        for action, rule in AUDIT_RULES.items()
        if group is TimelineGroup.ALL or rule.group is group
    ]


def _audit_filter(campaign_id: uuid.UUID, group: TimelineGroup) -> object:
    """Audit rows about the campaign or one of its lead sequences, limited to the tab's actions."""
    sequence_ids = (
        select(cast(EmailSequence.id, String))
        .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
        .where(CampaignLead.campaign_id == campaign_id)
    )
    return and_(
        or_(
            and_(AuditLog.object_type == "campaign", AuditLog.object_id == str(campaign_id)),
            and_(AuditLog.object_type == "email_sequence", AuditLog.object_id.in_(sequence_ids)),
        ),
        AuditLog.action.in_(_actions_for(group)),
    )


def audit_count(db: Session, campaign: Campaign, group: TimelineGroup) -> int:
    """How many recorded audit rows the tab shows (a whole-campaign action counts once)."""
    return (
        db.scalar(
            select(func.count(func.distinct(_group_key()))).where(
                _audit_filter(campaign.id, group)
            )
        )
        or 0
    )


def _keep(summary: Mapping[str, object] | None, keys: tuple[str, ...]) -> dict[str, object]:
    """Only the whitelisted summary keys: nothing else is ever copied into a timeline row."""
    data = summary or {}
    return {key: data[key] for key in keys if key in data}


def audit_events(db: Session, campaign: Campaign, group: TimelineGroup, limit: int) -> list[Event]:
    """The newest `limit` recorded events of the tab, with the actor's name.

    The rows of one whole-campaign action are one event, at the time of its newest row (T-669).
    """
    ranked = (
        select(
            AuditLog.id,
            func.row_number()
            .over(partition_by=_group_key(), order_by=(AuditLog.occurred_at.desc(), AuditLog.id))
            .label("position"),
        )
        .where(_audit_filter(campaign.id, group))
        .subquery()
    )
    rows = db.execute(
        select(AuditLog, User.name, User.email)
        .join(ranked, and_(ranked.c.id == AuditLog.id, ranked.c.position == 1))
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .order_by(AuditLog.occurred_at.desc(), AuditLog.id)
        .limit(limit)
    ).all()
    counts = _lead_counts(db, [value for entry, _, _ in rows if (value := _action_id(entry))])
    names = _lead_names(
        db,
        [
            entry.object_id
            for entry, _, _ in rows
            if entry.action in _LEAD_TITLES and entry.object_id and not _action_id(entry)
        ],
    )
    open_notes = _open_request_notes(db, campaign)
    noted: set[str] = set()
    events = []
    for entry, name, email in rows:
        rule = AUDIT_RULES[AuditAction(entry.action)]
        summary = entry.summary or {}
        details = _keep(summary, rule.keys)
        # The rep's note is not in the audit row (T-247); it exists only on a still-open request,
        # so only the newest request row of such a lead can show it.
        if entry.action == AuditAction.SEQUENCE_APPROVAL_REQUESTED.value:
            note = open_notes.get(entry.object_id or "")
            if note and entry.object_id not in noted:
                details["note"] = note
                noted.add(entry.object_id or "")
        title = rule.title(summary)
        actor_name = name or email
        action_id = _action_id(entry)
        # An old whole-campaign request has no action id: it keeps its earlier wording.
        old_campaign_row = action_id is None and summary.get("scope") == "campaign"
        if entry.action in _LEAD_TITLES and not old_campaign_row:
            actor = _shown_name(name, UNKNOWN_ACTOR)
            if action_id:
                leads = counts[action_id]
                title = _CAMPAIGN_TITLES[entry.action].format(
                    actor=actor, leads=_plural(leads, "lead")
                )
                details["leads"] = leads
            else:
                lead = names.get(entry.object_id or "", UNKNOWN_LEAD)
                requested = entry.action == AuditAction.SEQUENCE_APPROVAL_REQUESTED
                if lead == UNKNOWN_LEAD and requested:
                    lead = "a lead"  # mid-sentence
                title = _LEAD_TITLES[entry.action].format(lead=lead, actor=actor)
            details["names_actor"] = True  # the screen must not append "by ..." again
            actor_name = name
        events.append(
            Event(
                id=f"audit:{entry.id}",
                at=entry.occurred_at,
                group=rule.group,
                kind=rule.kind,
                title=title,
                actor_name=actor_name,
                actor_email=email,
                details=details,
            )
        )
    return events


def _open_request_notes(db: Session, campaign: Campaign) -> dict[str, str]:
    """Sequence id -> the rep's note, for leads whose approval request is still open."""
    return {
        str(sequence_id): note
        for sequence_id, note in db.execute(
            select(EmailSequence.id, EmailSequence.approval_request_note)
            .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
            .where(
                CampaignLead.campaign_id == campaign.id,
                EmailSequence.status == SequenceStatus.WAITING_FOR_APPROVAL,
                EmailSequence.approval_request_note.is_not(None),
            )
        )
    }


# --- Per-email events, derived from the queue and its send attempts (no extra writes). ---

_STEP_OF_MESSAGE = (
    select(OutreachMessage.id, EmailDraft.step)
    .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
    .subquery()
)


def _step_label(step: object) -> str:
    return STEP_LABELS.get(getattr(step, "value", str(step)), "Email")


def message_count(db: Session, campaign: Campaign, group: TimelineGroup) -> int:
    """Queued, sent, failed and retried rows of the campaign (the sending tab)."""
    if group not in (TimelineGroup.ALL, TimelineGroup.SENDING):
        return 0
    base = OutreachMessage.campaign_id == campaign.id
    queued = db.scalar(select(func.count()).select_from(OutreachMessage).where(base)) or 0
    sent = (
        db.scalar(
            select(func.count())
            .select_from(OutreachMessage)
            .where(base, OutreachMessage.sent_at.is_not(None))
        )
        or 0
    )
    failed = (
        db.scalar(
            select(func.count())
            .select_from(OutreachMessage)
            .where(base, OutreachMessage.status == OutreachMessageStatus.FAILED)
        )
        or 0
    )
    retried = db.scalar(_retry_query(campaign.id, select(func.count()))) or 0
    return queued + sent + failed + retried


def _retry_query(campaign_id: uuid.UUID, head: Select[Any]) -> Select[Any]:
    """Failed attempts that were followed by another try (the final failure is its own row)."""
    return (
        head.select_from(SendAttempt)
        .join(OutreachMessage, OutreachMessage.id == SendAttempt.message_id)
        .where(
            OutreachMessage.campaign_id == campaign_id,
            SendAttempt.error_class.is_not(None),
            or_(
                OutreachMessage.status != OutreachMessageStatus.FAILED,
                SendAttempt.attempt_number < OutreachMessage.attempts,
            ),
        )
    )


def message_events(
    db: Session, campaign: Campaign, group: TimelineGroup, limit: int
) -> list[Event]:
    """The newest `limit` queued, sent, failed and retried email events."""
    if group not in (TimelineGroup.ALL, TimelineGroup.SENDING):
        return []
    events: list[Event] = []

    def add(rows: Any, kind: str, verb: str, id_prefix: str) -> None:
        for message_id, person_id, at, step, *rest in rows:
            details: dict[str, object] = {
                "message_id": str(message_id),
                "person_id": str(person_id),
                "step": getattr(step, "value", str(step)),
            }
            title = f"{_step_label(step)} {verb}"
            if rest and rest[0]:
                details["error_class"] = rest[0]
                title += f" ({rest[0]})"
            events.append(
                Event(
                    id=f"{id_prefix}:{message_id}{':' + str(rest[1]) if len(rest) > 1 else ''}",
                    at=at,
                    group=TimelineGroup.SENDING,
                    kind=kind,
                    title=title,
                    details=details,
                )
            )

    def top(column: Any, *extra: Any, where: Any = None) -> Select[Any]:
        query = (
            select(
                OutreachMessage.id,
                OutreachMessage.person_id,
                column,
                _STEP_OF_MESSAGE.c.step,
                *extra,
            )
            .join(_STEP_OF_MESSAGE, _STEP_OF_MESSAGE.c.id == OutreachMessage.id)
            .where(OutreachMessage.campaign_id == campaign.id, column.is_not(None))
        )
        if where is not None:
            query = query.where(where)
        return query.order_by(column.desc()).limit(limit)

    add(db.execute(top(OutreachMessage.created_at)), "email_queued", "queued", "queued")
    add(db.execute(top(OutreachMessage.sent_at)), "email_sent", "sent", "sent")
    add(
        db.execute(
            top(
                OutreachMessage.updated_at,
                where=OutreachMessage.status == OutreachMessageStatus.FAILED,
            )
        ),
        "email_failed",
        "failed for good",
        "failed",
    )
    retries = db.execute(
        _retry_query(
            campaign.id,
            select(
                OutreachMessage.id,
                OutreachMessage.person_id,
                func.coalesce(SendAttempt.finished_at, SendAttempt.started_at),
                _STEP_OF_MESSAGE.c.step,
                SendAttempt.error_class,
                SendAttempt.attempt_number,
            ),
        )
        .join(_STEP_OF_MESSAGE, _STEP_OF_MESSAGE.c.id == OutreachMessage.id)
        .order_by(func.coalesce(SendAttempt.finished_at, SendAttempt.started_at).desc())
        .limit(limit)
    )
    add(retries, "email_retried", "attempt failed, will retry", "retry")
    return sorted(events, key=lambda event: event.at, reverse=True)[:limit]


# --- Replies and bounces, derived from the mail tables. ---


def _reply_query(campaign_id: uuid.UUID) -> Select[Any]:
    return (
        select(
            InboundMessage.id,
            InboundMessage.received_at,
            MailThread.person_id,
            ReplyClassification.category,
        )
        .join(MailThread, MailThread.id == InboundMessage.thread_id)
        .outerjoin(ReplyClassification, ReplyClassification.inbound_message_id == InboundMessage.id)
        .where(MailThread.campaign_id == campaign_id)
    )


def _bounce_query(campaign_id: uuid.UUID) -> Select[Any]:
    return (
        select(
            BounceRecord.id, BounceRecord.created_at, OutreachMessage.person_id, BounceRecord.kind
        )
        .join(OutreachMessage, OutreachMessage.id == BounceRecord.outreach_message_id)
        .where(OutreachMessage.campaign_id == campaign_id)
    )


def reply_count(db: Session, campaign: Campaign, group: TimelineGroup) -> int:
    """Replies plus bounces of the campaign (the replies tab)."""
    if group not in (TimelineGroup.ALL, TimelineGroup.REPLIES):
        return 0
    replies = db.scalar(select(func.count()).select_from(_reply_query(campaign.id).subquery()))
    bounces = db.scalar(select(func.count()).select_from(_bounce_query(campaign.id).subquery()))
    return (replies or 0) + (bounces or 0)


def reply_events(db: Session, campaign: Campaign, group: TimelineGroup, limit: int) -> list[Event]:
    """The newest `limit` reply, unsubscribe and bounce events."""
    if group not in (TimelineGroup.ALL, TimelineGroup.REPLIES):
        return []
    events: list[Event] = []
    for message_id, at, person_id, category in db.execute(
        _reply_query(campaign.id).order_by(InboundMessage.received_at.desc()).limit(limit)
    ):
        unsubscribed = category is ReplyCategory.UNSUBSCRIBE
        label = category.value.replace("_", " ") if category else "not classified yet"
        events.append(
            Event(
                id=f"reply:{message_id}",
                at=at,
                group=TimelineGroup.REPLIES,
                kind="unsubscribed" if unsubscribed else "reply_received",
                title="Prospect unsubscribed" if unsubscribed else f"Reply received: {label}",
                details={
                    "inbound_message_id": str(message_id),
                    "person_id": str(person_id),
                    "category": category.value if category else None,
                },
            )
        )
    for bounce_id, at, person_id, kind in db.execute(
        _bounce_query(campaign.id).order_by(BounceRecord.created_at.desc()).limit(limit)
    ):
        bounce_kind = kind.value if isinstance(kind, BounceKind) else str(kind)
        events.append(
            Event(
                id=f"bounce:{bounce_id}",
                at=at,
                group=TimelineGroup.REPLIES,
                kind="bounced",
                title=f"Email bounced ({bounce_kind})",
                details={
                    "bounce_id": str(bounce_id),
                    "person_id": str(person_id),
                    "kind": bounce_kind,
                },
            )
        )
    return sorted(events, key=lambda event: event.at, reverse=True)[:limit]


# --- Backfill for campaigns created before the events were recorded. ---


def backfill_events(db: Session, campaign: Campaign, group: TimelineGroup) -> list[Event]:
    """History rebuilt at read time from existing timestamps, flagged `backfilled`.

    A row is produced only when no live audit event of the same kind exists, so a campaign that
    already records an event never shows it twice. Nothing is written.
    """
    recorded = set(
        db.scalars(
            select(AuditLog.action).where(_audit_filter(campaign.id, TimelineGroup.ALL)).distinct()
        )
    )

    def missing(kind: str) -> bool:
        return BACKFILL_COVERED_BY[kind].value not in recorded

    events: list[Event] = []

    def add(
        kind: str,
        at: datetime | None,
        group_: TimelineGroup,
        title: str,
        details: dict[str, object],
    ) -> None:
        if at is not None and (group is TimelineGroup.ALL or group is group_) and missing(kind):
            events.append(
                Event(
                    id=f"backfill:{kind}:{campaign.id}",
                    at=at,
                    group=group_,
                    kind=kind,
                    title=title,
                    actor_name=None,
                    details=details,
                    backfilled=True,
                )
            )

    leads = (
        db.scalar(
            select(func.count())
            .select_from(CampaignLead)
            .where(CampaignLead.campaign_id == campaign.id)
        )
        or 0
    )
    add(
        "campaign_created",
        campaign.created_at,
        TimelineGroup.SETUP,
        f"Campaign created with {_plural(leads, 'lead')}",
        {
            "lead_count": leads,
            "mailbox_id": str(campaign.mailbox_id) if campaign.mailbox_id else None,
            "target_completion_date": (
                campaign.target_completion_date.isoformat()
                if campaign.target_completion_date
                else None
            ),
        },
    )
    first_sequence, sequences = db.execute(
        select(func.min(EmailSequence.created_at), func.count())
        .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
        .where(CampaignLead.campaign_id == campaign.id)
    ).one()
    add(
        "drafting_started",
        first_sequence,
        TimelineGroup.DRAFTING,
        "Drafting started",
        {"sequences": sequences},
    )
    drafts, last_draft = db.execute(
        select(func.count(), func.max(EmailDraft.created_at))
        .join(EmailSequence, EmailSequence.id == EmailDraft.sequence_id)
        .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
        .where(CampaignLead.campaign_id == campaign.id)
    ).one()
    add(
        "lead_drafted",
        last_draft,
        TimelineGroup.DRAFTING,
        f"{_plural(drafts, 'draft')} generated",
        {"drafts": drafts},
    )
    add(
        "campaign_approved",
        campaign.drafts_approved_at,
        TimelineGroup.APPROVALS,
        "Campaign drafts approved by an admin",
        {},
    )
    started = db.scalar(
        select(func.min(OutreachMessage.created_at)).where(
            OutreachMessage.campaign_id == campaign.id
        )
    )
    add(
        "campaign_started",
        started,
        TimelineGroup.SENDING,
        "Campaign started: emails queued",
        {
            "scheduled_start_at": (
                campaign.scheduled_start_at.isoformat() if campaign.scheduled_start_at else None
            )
        },
    )
    if campaign.status is CampaignStatus.COMPLETED:
        add(
            "campaign_completed",
            campaign.updated_at,
            TimelineGroup.SENDING,
            "Campaign completed: nothing is left to send",
            {},
        )
    return events
