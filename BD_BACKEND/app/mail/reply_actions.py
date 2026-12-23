"""Apply what a reply means: stop the sequence, opt out, flag the rep, record the contact (M6-A5).

Needed because classifying a reply changes nothing by itself. This is where a reply changes
behaviour (D-082, D-093, D-094): out-of-office is only recorded and the sequence continues; every
other category cancels the later steps; an unsubscribe also opts the sender out; unclear and
unclassified replies stop the sequence and ask the rep to label them. Each reply also writes an
inbound `Touch` and a timeline `LeadEvent` and sets `Person.replied_at` (M6-A5 decision 3), the
field eligibility reads to keep repliers out of new campaigns.

Every effect is safe to repeat (M6-A5 decision 8): cancelling is idempotent, the opt-out returns
the active one, and the Touch and LeadEvent are looked up before they are written, so a retried
job or a relabel never duplicates them. Nothing here commits; the poller task (M6-A6) and the
reply API (M6-A7) own the transaction, the permission checks and the relabel/simulate audit.
"""

import uuid
from datetime import datetime
from typing import Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.campaigns.models import Campaign
from app.compliance.reply_opt_outs import record_reply_opt_out
from app.core.clock import now
from app.core.models import User
from app.leads.models import (
    LeadEvent,
    Person,
    PersonEmail,
    Touch,
    TouchChannel,
    TouchDirection,
    TouchStatus,
)
from app.mail.bounces import cancel_pending_messages
from app.mail.models import (
    BounceKind,
    BounceRecord,
    ClassificationMethod,
    InboundMessage,
    MailThread,
    ReplyCategory,
    ReplyClassification,
)
from app.mail.reply_contracts import InboundCandidate, ReplyOutcome
from app.mail.triage import TriageResult
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.sending import cancel_remaining_steps, complete_campaign_if_done

REPLY_RECEIVED_EVENT: Final = "reply.received"
REPLY_RELABELED_EVENT: Final = "reply.relabeled"
AUDIT_OBJECT_TYPE: Final = "reply_classification"
# Out-of-office is the only category after which the sequence continues (D-093). "Other" is
# listed too so that a person choosing it never triggers an action (T-675).
_CONTINUES_SEQUENCE: Final = frozenset({ReplyCategory.OUT_OF_OFFICE, ReplyCategory.OTHER})
# Categories a rep must label before the reply counts as understood (D-094).
_NEEDS_ATTENTION: Final = frozenset({ReplyCategory.UNCLEAR, ReplyCategory.UNCLASSIFIED})
# A rep picks one of the six real categories; the two fallbacks are only set by the app.
_FALLBACKS: Final = _NEEDS_ATTENTION


class InvalidManualLabelError(ValueError):
    """A rep tried to label a reply "unclear" or "unclassified", which only the app may set."""


def _stops_sequence(category: ReplyCategory) -> bool:
    """True for every category except out-of-office (D-093)."""
    return category not in _CONTINUES_SEQUENCE


def _context(db: Session, inbound: InboundMessage) -> tuple[MailThread, Person, Campaign]:
    """The thread, lead and campaign a stored reply belongs to (CASCADE parents of the thread)."""
    thread = db.get(MailThread, inbound.thread_id)
    assert thread is not None  # inbound_messages.thread_id is a CASCADE foreign key
    person = db.get(Person, thread.person_id)
    campaign = db.get(Campaign, thread.campaign_id)
    assert person is not None and campaign is not None  # CASCADE parents of the thread
    return thread, person, campaign


def _answered_message(db: Session, thread: MailThread) -> OutreachMessage | None:
    """The sequence step the prospect answered: the latest sent one of this lead and campaign."""
    return db.scalars(
        select(OutreachMessage)
        .where(
            OutreachMessage.person_id == thread.person_id,
            OutreachMessage.campaign_id == thread.campaign_id,
            OutreachMessage.status == OutreachMessageStatus.SENT,
        )
        .order_by(OutreachMessage.sent_at.desc())
        .limit(1)
    ).first()


def _reply_was_recorded(db: Session, thread: MailThread, inbound: InboundMessage) -> bool:
    """True when an earlier run already wrote this reply's "reply.received" timeline event."""
    return (
        db.scalars(
            select(LeadEvent.id)
            .where(
                LeadEvent.person_id == thread.person_id,
                LeadEvent.event_type == REPLY_RECEIVED_EVENT,
                LeadEvent.detail.op("->>")("inbound_message_id") == str(inbound.id),
            )
            .limit(1)
        ).first()
        is not None
    )


def _write_reply_history(
    db: Session,
    inbound: InboundMessage,
    thread: MailThread,
    campaign: Campaign,
    category: ReplyCategory,
    answered: OutreachMessage | None,
) -> bool:
    """Write the inbound Touch and the "reply.received" LeadEvent once per reply.

    Returns:
        True when the reply was recorded now, False when an earlier run already did (the
        lookup-before-write of M6-A5 decision 8; neither table has a key to enforce it).
    """
    inbound_id = str(inbound.id)
    if _reply_was_recorded(db, thread, inbound):
        return False
    db.add(
        Touch(
            person_id=thread.person_id,
            channel=TouchChannel.EMAIL,
            direction=TouchDirection.INBOUND,
            rep_id=campaign.owner_id,
            status=TouchStatus.REPLIED,
            occurred_at=inbound.received_at,
            campaign_id=campaign.id,
            outreach_message_id=answered.id if answered is not None else None,
        )
    )
    db.add(
        LeadEvent(
            person_id=thread.person_id,
            event_type=REPLY_RECEIVED_EVENT,
            # Ids and the category only: never the address or any reply text.
            detail={"inbound_message_id": inbound_id, "category": category.value},
            campaign_id=campaign.id,
            outreach_message_id=answered.id if answered is not None else None,
            occurred_at=inbound.received_at,
        )
    )
    return True


def _mark_replied(person: Person, moment: datetime) -> None:
    """Set `replied_at` to the latest reply time, so eligibility keeps the lead out (decision 3)."""
    if person.replied_at is None or person.replied_at < moment:
        person.replied_at = moment


def _opt_out_and_cancel(
    db: Session, sender: str, inbound_id: uuid.UUID | None, moment: datetime
) -> int:
    """Opt the sender out, cancel every waiting email to that address, mark its leads replied.

    Shared by an unsubscribe reply and the D-080 exception so the rule exists once (decision 4).

    Returns:
        How many waiting messages were cancelled.
    """
    record_reply_opt_out(db, email=sender, inbound_message_id=inbound_id)
    addresses = db.scalars(
        select(PersonEmail).where(PersonEmail.normalized_address == sender)
    ).all()
    cancelled = 0
    for address in addresses:
        cancelled += cancel_pending_messages(db, address.id)
        person = db.get(Person, address.person_id)
        if person is not None:
            _mark_replied(person, moment)
    return cancelled


def _audit_stop(db: Session, classification_id: uuid.UUID, category: ReplyCategory) -> None:
    """Audit that a reply stopped the sequence (ids and category only, no address or text)."""
    record(
        db,
        action=AuditAction.REPLY_SEQUENCE_STOPPED,
        object_type=AUDIT_OBJECT_TYPE,
        object_id=str(classification_id),
        summary={"source": "reply", "category": category.value},
    )


def _apply_effects(
    db: Session,
    inbound: InboundMessage,
    classification: ReplyClassification,
    *,
    audit_stop: bool,
) -> ReplyOutcome:
    """Run the effects of the classification's current category; every step is repeatable."""
    category = classification.category
    thread, person, campaign = _context(db, inbound)
    answered = _answered_message(db, thread)
    _write_reply_history(db, inbound, thread, campaign, category, answered)
    stopped = _stops_sequence(category)
    if stopped:
        _mark_replied(person, inbound.received_at)
        if answered is not None:
            cancel_remaining_steps(db, answered)
        complete_campaign_if_done(db, campaign)
        if audit_stop:
            _audit_stop(db, classification.id, category)
    if category is ReplyCategory.UNSUBSCRIBE:
        _opt_out_and_cancel(
            db, inbound.from_address.strip().lower(), inbound.id, inbound.received_at
        )
        complete_campaign_if_done(db, campaign)
    return ReplyOutcome(
        inbound_message_id=inbound.id,
        category=category,
        method=classification.method,
        stopped_sequence=stopped,
        opted_out=category is ReplyCategory.UNSUBSCRIBE,
        needs_rep_attention=category in _NEEDS_ATTENTION,
    )


def _bounce_outcome(inbound: InboundMessage, bounce: BounceRecord) -> ReplyOutcome:
    """The outcome of a bounce notice: no category, and a permanent one stopped the sequence."""
    return ReplyOutcome(
        inbound_message_id=inbound.id,
        category=None,
        method=None,
        stopped_sequence=bounce.kind is BounceKind.PERMANENT,
        bounce=bounce.kind,
    )


def _close_automatic_opt_out(classification: ReplyClassification) -> None:
    """Mark a new rule-detected unsubscribe handled: the opt-out needs no action (T-676).

    `handled_by` stays empty, which is how the screens tell it apart from a rep's handling. A
    handled reply starts no SLA reminder.
    """
    if (
        classification.method is ClassificationMethod.RULE
        and classification.category is ReplyCategory.UNSUBSCRIBE
        and classification.handled_at is None
    ):
        classification.handled_at = now()


def apply_reply_outcome(db: Session, inbound: InboundMessage, result: TriageResult) -> ReplyOutcome:
    """Apply the effects of one triaged reply and describe them for the alert code (M6-B).

    A bounce has already been acted on by `record_bounce` (invalid address, retry), so it only
    returns its outcome. A real reply writes its history and, unless it is out-of-office,
    stops the sequence, sets `replied_at` and audits `reply.sequence_stopped`; an unsubscribe also
    opts the sender out. The audit event is written only the first time the reply is recorded.

    Args:
        db: Session of the caller's transaction; the caller commits.
        inbound: The stored reply.
        result: What `triage_inbound` returned for it.

    Returns:
        The outcome, with `needs_rep_attention` set for unclear and unclassified replies.
    """
    if result.bounce is not None:
        return _bounce_outcome(inbound, result.bounce)
    assert result.classification is not None  # TriageResult sets exactly one of the two
    thread, _, _ = _context(db, inbound)
    first_time = not _reply_was_recorded(db, thread, inbound)
    if first_time:
        _close_automatic_opt_out(result.classification)
    return _apply_effects(db, inbound, result.classification, audit_stop=first_time)


def apply_unsubscribe_exception(db: Session, candidate: InboundCandidate) -> ReplyOutcome:
    """Opt out the sender of a new "Unsubscribe" email that matched no thread (D-080).

    No reply row is created here (the poller adds the Inbox entry afterwards, T-676): the
    sender is opted out by fixed rule (no AI), every waiting email to that address is cancelled
    and the matching leads are marked as replied. The opt-out audit is written by
    `record_reply_opt_out`.

    Args:
        db: Session of the caller's transaction; the caller commits.
        candidate: The email as the mail source reported it.

    Returns:
        An outcome with no inbound message, `opted_out=True`, and `stopped_sequence` true when
        a waiting email was cancelled.

    Raises:
        OptOutEmailError: If the sender address is blank, too long or not shaped like an email.
    """
    sender = candidate.from_address.strip().lower()
    cancelled = _opt_out_and_cancel(db, sender, None, candidate.received_at)
    if cancelled:
        record(
            db,
            action=AuditAction.REPLY_SEQUENCE_STOPPED,
            object_type=AUDIT_OBJECT_TYPE,
            summary={"source": "unsubscribe_exception", "cancelled_messages": cancelled},
        )
    return ReplyOutcome(
        inbound_message_id=None,
        category=None,
        method=None,
        stopped_sequence=cancelled > 0,
        opted_out=True,
    )


def keep_ai_result(classification: ReplyClassification) -> None:
    """Remember the app's own result (AI or fixed rule) before a person changes or confirms it.

    Only the first call stores anything, so later changes never overwrite the original.
    """
    by_person = classification.method is ClassificationMethod.MANUAL
    if classification.ai_category is None and not by_person:
        classification.ai_category = classification.category


def apply_manual_label(
    db: Session, actor: User, inbound: InboundMessage, category: ReplyCategory
) -> ReplyOutcome:
    """Record a rep's label for a reply and re-run the effects of the new category.

    Used by the reply API (M6-A7), which checks the permission and writes the `reply.relabeled`
    audit event. Relabeling to a stopping category stops the sequence and opts out, idempotently
    (decision 8 of M6). Relabeling to out-of-office only records the label and an event: steps
    already cancelled are not restored (M6-A5 decision 6). Each real change adds one timeline
    event; repeating the same label adds nothing.

    Args:
        db: Session of the caller's transaction; the caller commits.
        actor: The rep relabeling the reply.
        inbound: The stored reply.
        category: One of the six real categories.

    Returns:
        The outcome for the new category.

    Raises:
        InvalidManualLabelError: If `category` is "unclear" or "unclassified".
    """
    if category in _FALLBACKS:
        raise InvalidManualLabelError(category.value)
    classification = db.scalars(
        select(ReplyClassification).where(ReplyClassification.inbound_message_id == inbound.id)
    ).one_or_none()
    previous = classification.category if classification is not None else None
    if classification is None:
        classification = ReplyClassification(
            inbound_message_id=inbound.id, category=category, method=ClassificationMethod.MANUAL
        )
        db.add(classification)
    else:
        keep_ai_result(classification)
        classification.category = category
        classification.method = ClassificationMethod.MANUAL
        # The AI's guess no longer describes the label, so its score and model are cleared.
        classification.confidence = None
        classification.model_name = None
    db.flush()
    changed = previous is not category
    if changed:
        thread, _, campaign = _context(db, inbound)
        db.add(
            LeadEvent(
                person_id=thread.person_id,
                event_type=REPLY_RELABELED_EVENT,
                detail={
                    "inbound_message_id": str(inbound.id),
                    "category": category.value,
                    "previous": previous.value if previous is not None else None,
                },
                actor_id=actor.id,
                campaign_id=campaign.id,
                occurred_at=now(),
            )
        )
    # Audit the stop only when this label is what first stops the sequence (out-of-office
    # before, or no earlier classification); an unclear reply was already stopped.
    audit_stop = _stops_sequence(category) and (previous is None or not _stops_sequence(previous))
    return _apply_effects(db, inbound, classification, audit_stop=audit_stop)
