"""Reply queries and actions: list, detail, mark handled, relabel and simulate (M6-A7, T-675).

Needed so reps can work their replies (D-105) and the admin can try the pipeline without a real
inbox. Business rules live here; replies_api.py is a thin wrapper. Scope (M6-A7 decisions 2, 6, 7):
- Reading: a rep sees replies of campaigns they own or were granted a view of, and of leads they
  own; admins see all, read-only. Another rep's reply is "not found", never
  "forbidden", so its existence is not revealed.
- Acting (mark handled, relabel): only the campaign owner or the lead owner. Everyone else,
  including a view-granted rep, gets "not found".
- The list holds classified replies only; a reply still waiting for triage and a bounce notice
  (which has no category, M6-A5 decision 5) never appear. A waiting reply can still be opened by
  its id and handled manually; a bounce notice never can.
- Marking handled and relabeling lock the reply, so of two people acting at once only the first
  wins and a handled reply is never changed.
Every thread text is plain text (no email HTML). Functions flush and audit but never commit: the
route owns the transaction, like the outreach routes.
"""

import uuid
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import Row, Select, exists, func, or_, select
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.campaigns.models import Campaign
from app.compliance.reply_opt_outs import has_active_opt_out
from app.core.clock import now
from app.core.models import User, UserRole
from app.core.visibility import viewable_owner_ids
from app.leads.models import Person, PersonEmail
from app.mail.inbound import IngestKind, ingest_candidate
from app.mail.models import (
    HANDLED_NOTE_MAX_LENGTH,
    BounceRecord,
    ClassificationMethod,
    HandledVia,
    InboundMessage,
    MailThread,
    OutboxMessage,
    ReplyCategory,
    ReplyClassification,
)
from app.mail.reply_actions import InvalidManualLabelError, apply_manual_label, keep_ai_result
from app.mail.reply_schemas import ReplyDetail, ReplyListItem, ReplyListResponse, ThreadEntry
from app.mail.senders import sent_email_text
from app.mail.simulate import SimulationTargetNotFoundError, build_simulated_candidate
from app.outreach.models import OutreachMessage, OutreachMessageStatus

# The two categories the app sets itself; the rep must label these (D-094).
NEEDS_ATTENTION_CATEGORIES: Final = (ReplyCategory.UNCLEAR, ReplyCategory.UNCLASSIFIED)
# Results after which a person's new result means the owners were never alerted (M6 decision 4).
_NEVER_ALERTED: Final = (None, ReplyCategory.OUT_OF_OFFICE)
# Results that alert nobody.
_NO_ALERT: Final = (ReplyCategory.OUT_OF_OFFICE, ReplyCategory.OTHER)
# Shown when "Handle by AI" is not possible.
_REASON_NOT_CLASSIFIED: Final = "The AI has not classified this reply yet."
_REASON_NO_RESULT: Final = "The AI has not given a result for this reply."
_REASON_UNSURE: Final = "The AI was not sure about this reply."
_REASON_SET_BY_PERSON: Final = "A person has already set the result for this reply."


class ReplyNotFoundError(Exception):
    """No such classified reply, or the actor may not see it or act on it."""


class ReplyNotRelabelableError(Exception):
    """Only an unclear or unclassified reply can be relabeled (M6-A7 decision 3)."""


class ReplyAlreadyHandledError(Exception):
    """Someone already marked the reply handled; nothing was changed."""


class NoAiResultError(Exception):
    """"Handle by AI" was asked for a reply that has no AI result to accept."""


class InvalidHandlingError(ValueError):
    """The result or note sent with "mark handled" is not allowed; the text is safe to show."""


class SimulationNotSentError(Exception):
    """The chosen queue row has no sent email yet, so there is nothing to answer."""


class SimulationNotStoredError(Exception):
    """The fake reply was not stored as a new reply (it was dropped or already existed)."""


@dataclass(frozen=True, slots=True)
class HandleOutcome:
    """The updated reply, and whether the owners still have to be alerted after the commit."""

    detail: ReplyDetail
    send_alert: bool


@dataclass(frozen=True, slots=True)
class ReplyFilters:
    """Optional list filters (M6-A7 decision 7)."""

    campaign_id: uuid.UUID | None = None
    category: ReplyCategory | None = None
    handled: bool | None = None
    needs_attention: bool | None = None


def _is_privileged(actor: User) -> bool:
    """admins read every reply (read-only)."""
    return actor.role == UserRole.ADMIN


def _base_query(actor: User, *, include_unclassified: bool = False) -> Select[Any]:
    """Replies joined to their thread, campaign and lead, limited to what is visible.

    By default the inner join on the classification hides untriaged replies and bounce notices.
    With `include_unclassified` a reply without a classification is returned too (its second
    column is None); bounce notices stay hidden.
    """
    query = (
        select(
            InboundMessage,
            ReplyClassification,
            MailThread,
            Campaign.name,
            Campaign.owner_id,
            Person.first_name,
            Person.last_name,
            Person.owner_id,
        )
        .join(
            ReplyClassification,
            ReplyClassification.inbound_message_id == InboundMessage.id,
            isouter=include_unclassified,
        )
        .join(MailThread, MailThread.id == InboundMessage.thread_id)
        .join(Campaign, Campaign.id == MailThread.campaign_id)
        .join(Person, Person.id == MailThread.person_id)
    )
    if include_unclassified:
        query = query.where(~exists().where(BounceRecord.inbound_message_id == InboundMessage.id))
    if not _is_privileged(actor):
        # A lead owner must see the reply they are asked to act on (decision 2).
        query = query.where(
            or_(Campaign.owner_id.in_(viewable_owner_ids(actor)), Person.owner_id == actor.id)
        )
    return query


def _can_act(actor: User, campaign_owner_id: uuid.UUID, lead_owner_id: uuid.UUID | None) -> bool:
    """True for the campaign owner or the lead owner, who must also be a rep (HANDLE_REPLY)."""
    return actor.role is UserRole.REP and actor.id in (campaign_owner_id, lead_owner_id)


def _is_auto_opted_out(classification: ReplyClassification | None) -> bool:
    """True for a rule-detected unsubscribe the app handled itself (no person as handler)."""
    return (
        classification is not None
        and classification.method is ClassificationMethod.RULE
        and classification.category is ReplyCategory.UNSUBSCRIBE
        and classification.handled_at is not None
        and classification.handled_by is None
    )


def _original_from_draft(db: Session, thread: MailThread) -> ThreadEntry | None:
    """The latest sent email of the thread, rebuilt from its draft."""
    message = db.scalars(
        select(OutreachMessage)
        .where(
            OutreachMessage.thread_id == thread.id,
            OutreachMessage.status == OutreachMessageStatus.SENT,
        )
        .order_by(OutreachMessage.sent_at.desc())
        .limit(1)
    ).first()
    if message is None or message.sent_at is None:
        return None
    text = sent_email_text(db, message)
    if text is None:
        return None
    return ThreadEntry(
        direction="outbound",
        subject=text[0],
        text_body=text[1],
        occurred_at=message.sent_at,
        is_selected=False,
    )


def _to_item(row: Row[Any]) -> ReplyListItem:
    """Map one joined row to a list item."""
    inbound, classification, thread, campaign_name, _, first_name, last_name, _ = row
    return ReplyListItem(
        reply_id=inbound.id,
        campaign_id=thread.campaign_id,
        campaign_name=campaign_name,
        lead_name=" ".join(part for part in (first_name, last_name) if part),
        from_address=inbound.from_address,
        subject=inbound.subject,
        category=ReplyCategory.UNCLASSIFIED if classification is None else classification.category,
        method="none" if classification is None else classification.method.value,
        confidence=(
            None
            if classification is None or classification.confidence is None
            else float(classification.confidence)
        ),
        received_at=inbound.received_at,
        handled_at=None if classification is None else classification.handled_at,
        needs_attention=(
            classification is None or classification.category in NEEDS_ATTENTION_CATEGORIES
        ),
        is_simulated=inbound.is_simulated,
        auto_opted_out=_is_auto_opted_out(classification),
    )


def list_replies(
    db: Session, actor: User, filters: ReplyFilters, *, limit: int, offset: int
) -> ReplyListResponse:
    """One page of classified replies, newest first, limited to what the actor may see."""
    query = _base_query(actor)
    if filters.campaign_id is not None:
        query = query.where(MailThread.campaign_id == filters.campaign_id)
    if filters.category is not None:
        query = query.where(ReplyClassification.category == filters.category)
    if filters.handled is not None:
        handled_clause = ReplyClassification.handled_at.is_not(None)
        query = query.where(handled_clause if filters.handled else ~handled_clause)
    if filters.needs_attention is not None:
        attention_clause = ReplyClassification.category.in_(NEEDS_ATTENTION_CATEGORIES)
        query = query.where(attention_clause if filters.needs_attention else ~attention_clause)

    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    rows = db.execute(
        query.order_by(InboundMessage.received_at.desc(), InboundMessage.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return ReplyListResponse(
        items=[_to_item(row) for row in rows], total=total, limit=limit, offset=offset
    )


def _load_row(
    db: Session, actor: User, reply_id: uuid.UUID, *, include_unclassified: bool = False
) -> Row[Any]:
    """The visible joined row of one reply, freshly read.

    Raises:
        ReplyNotFoundError: No such reply, or the actor may not see it.
    """
    query = _base_query(actor, include_unclassified=include_unclassified)
    # populate_existing: after waiting for a lock, never answer from an earlier cached read.
    row = db.execute(
        query.where(InboundMessage.id == reply_id).execution_options(populate_existing=True)
    ).one_or_none()
    if row is None:
        raise ReplyNotFoundError
    return row


def _thread_entries(db: Session, thread: MailThread, selected_id: uuid.UUID) -> list[ThreadEntry]:
    """Every sent email and stored reply of the thread as plain text, oldest first."""
    sent = db.execute(
        select(OutboxMessage, OutreachMessage.sent_at)
        .join(OutreachMessage, OutreachMessage.id == OutboxMessage.outreach_message_id)
        .where(OutreachMessage.thread_id == thread.id)
    ).all()
    # Bounce notices are not conversation: leave them out, like the list does.
    replies = db.scalars(
        select(InboundMessage).where(
            InboundMessage.thread_id == thread.id,
            ~exists().where(BounceRecord.inbound_message_id == InboundMessage.id),
        )
    ).all()
    entries = [
        ThreadEntry(
            direction="outbound",
            subject=copy.subject,
            text_body=copy.body_text,
            occurred_at=sent_at or copy.created_at,
            is_selected=False,
        )
        for copy, sent_at in sent
    ]
    entries += [
        ThreadEntry(
            direction="inbound",
            subject=reply.subject,
            text_body=reply.body_text,
            occurred_at=reply.received_at,
            is_selected=reply.id == selected_id,
        )
        for reply in replies
    ]
    return sorted(entries, key=lambda entry: (entry.occurred_at, entry.direction))


def _ai_choice(
    classification: ReplyClassification | None,
) -> tuple[ReplyCategory | None, str | None]:
    """The result "Handle by AI" would accept, or else the reason it is not possible."""
    if classification is None:
        return None, _REASON_NOT_CLASSIFIED
    if classification.method is ClassificationMethod.MANUAL:
        return None, _REASON_SET_BY_PERSON
    if classification.category is ReplyCategory.UNCLEAR:
        return None, _REASON_UNSURE
    if classification.category is ReplyCategory.UNCLASSIFIED:
        return None, _REASON_NO_RESULT
    return classification.category, None


def _handler_name(db: Session, user_id: uuid.UUID | None) -> str | None:
    """The handler's display name (email when no name), or None if unknown."""
    user = None if user_id is None else db.get(User, user_id)
    return None if user is None else user.name or user.email


def _lead_opted_out(db: Session, person_id: uuid.UUID, sender: str) -> bool:
    """True when the sender or any address of the lead has an active opt-out (D-066)."""
    addresses = set(
        db.scalars(
            select(PersonEmail.normalized_address).where(PersonEmail.person_id == person_id)
        )
    )
    addresses.add(sender.strip().lower())
    return has_active_opt_out(db, addresses)


def _detail_of(db: Session, actor: User, row: Row[Any]) -> ReplyDetail:
    """Build the detail (list fields, what the actor may choose and the thread) from one row."""
    item = _to_item(row)
    inbound, classification, thread = row[0], row[1], row[2]
    ai_result, ai_unavailable_reason = _ai_choice(classification)
    entries = _thread_entries(db, thread, inbound.id)
    # An unsubscribe email quotes nothing, so without a stored copy (real sends keep none) the
    # email it answers is rebuilt from the draft.
    if item.auto_opted_out and all(entry.direction != "outbound" for entry in entries):
        original = _original_from_draft(db, thread)
        if original is not None:
            entries.insert(0, original)
    return ReplyDetail(
        **item.model_dump(),
        can_act=_can_act(actor, row[4], row[7]),
        thread=entries,
        ai_result=ai_result,
        ai_unavailable_reason=ai_unavailable_reason,
        lead_opted_out=_lead_opted_out(db, thread.person_id, inbound.from_address),
        handled_via=None if classification is None else classification.handled_via,
        handled_by_name=(
            None if classification is None else _handler_name(db, classification.handled_by)
        ),
        handled_note=None if classification is None else classification.handled_note,
    )


def get_reply_detail(db: Session, actor: User, reply_id: uuid.UUID) -> ReplyDetail:
    """One reply with the whole conversation.

    Raises:
        ReplyNotFoundError: No such reply, or it is another rep's.
    """
    return _detail_of(db, actor, _load_row(db, actor, reply_id, include_unclassified=True))


def _lock_actionable(
    db: Session, actor: User, reply_id: uuid.UUID, *, include_unclassified: bool = False
) -> Row[Any]:
    """Lock a reply the actor may act on and return its current row.

    The lock is held until the caller commits or rolls back. It is on the inbound message, which
    exists even without a classification and which a concurrent triage insert must also wait for.

    Raises:
        ReplyNotFoundError: Missing, not visible, or visible read-only (decision 2).
    """
    # Check access first so nobody can lock a reply they may not act on.
    row = _load_row(db, actor, reply_id, include_unclassified=include_unclassified)
    if not _can_act(actor, row[4], row[7]):
        raise ReplyNotFoundError
    db.execute(select(InboundMessage.id).where(InboundMessage.id == reply_id).with_for_update())
    return _load_row(db, actor, reply_id, include_unclassified=include_unclassified)


def _clean_handling(
    via: HandledVia, category: ReplyCategory | None, note: str | None
) -> tuple[ReplyCategory | None, str | None]:
    """Check the choice sent with "mark handled" and trim the note.

    Raises:
        InvalidHandlingError: A missing or forbidden result, missing "Other" text, a note that is
            too long or not plain text, or a result or note sent with "Handle by AI".
    """
    cleaned = (note or "").strip() or None
    if via is HandledVia.AI:
        if category is not None or cleaned is not None:
            raise InvalidHandlingError("Handle by AI takes no result or note")
        return None, None
    if category is None or category in NEEDS_ATTENTION_CATEGORIES:
        raise InvalidHandlingError("Pick a result")
    if category is ReplyCategory.OTHER and cleaned is None:
        raise InvalidHandlingError("Type a short text for Other")
    if cleaned is not None and (len(cleaned) > HANDLED_NOTE_MAX_LENGTH or "\x00" in cleaned):
        raise InvalidHandlingError("The note must be plain text of up to 200 characters")
    return category, cleaned


def _apply_manual_result(
    db: Session,
    actor: User,
    inbound: InboundMessage,
    classification: ReplyClassification | None,
    category: ReplyCategory,
) -> ReplyClassification:
    """Store the rep's result and run its actions when it differs from the current one.

    The same result as before runs nothing. "Other" runs nothing. Any other change goes through
    `apply_manual_label`, so actions are the ones the AI result would trigger, each only once;
    opt-outs are never removed and cancelled emails never restored.
    """
    if classification is not None and classification.category is category:
        keep_ai_result(classification)
        return classification
    if category is ReplyCategory.OTHER:
        if classification is None:
            classification = ReplyClassification(
                inbound_message_id=inbound.id,
                category=category,
                method=ClassificationMethod.MANUAL,
            )
            db.add(classification)
        else:
            keep_ai_result(classification)
            classification.category = category
            classification.method = ClassificationMethod.MANUAL
            classification.confidence = None
            classification.model_name = None
    else:
        apply_manual_label(db, actor, inbound, category)
        classification = db.scalars(
            select(ReplyClassification).where(
                ReplyClassification.inbound_message_id == inbound.id
            )
        ).one()
    return classification


def mark_handled(
    db: Session,
    actor: User,
    reply_id: uuid.UUID,
    *,
    via: HandledVia,
    category: ReplyCategory | None = None,
    note: str | None = None,
    ip_address: str | None = None,
) -> HandleOutcome:
    """Record that the rep answered the reply (D-105) and what its result is (T-675).

    Ends the SLA reminders. Result, note, handled state, actions and audit event are only
    flushed here: the caller commits them together, or nothing.

    Args:
        via: Accept the AI's result, or choose one.
        category: Manual only: the chosen result.
        note: Manual only: optional note; the text itself for "other".

    Returns:
        The updated reply, and whether the usual reply alert is now due (a result that was
        never alerted, out-of-office or none, became one that is).

    Raises:
        InvalidHandlingError: The result or note is not allowed.
        ReplyNotFoundError: No such reply, or the actor is neither campaign nor lead owner.
        ReplyAlreadyHandledError: Somebody handled it first.
        NoAiResultError: "Handle by AI" without an AI result.
    """
    category, note = _clean_handling(via, category, note)
    row = _lock_actionable(db, actor, reply_id, include_unclassified=True)
    inbound: InboundMessage = row[0]
    classification: ReplyClassification | None = row[1]
    if classification is not None and classification.handled_at is not None:
        raise ReplyAlreadyHandledError
    previous = None if classification is None else classification.category
    send_alert = False
    if via is HandledVia.AI:
        if classification is None or _ai_choice(classification)[0] is None:
            raise NoAiResultError
        keep_ai_result(classification)
    else:
        assert category is not None  # _clean_handling requires it for a manual choice
        classification = _apply_manual_result(db, actor, inbound, classification, category)
        send_alert = category is not previous and previous in _NEVER_ALERTED
        send_alert = send_alert and category not in _NO_ALERT
    classification.handled_at = now()
    classification.handled_by = actor.id
    classification.handled_via = via
    classification.handled_note = note
    db.flush()
    record(
        db,
        action=AuditAction.REPLY_HANDLED,
        actor_user_id=actor.id,
        object_type="reply",
        object_id=str(reply_id),
        # Results only: the note may hold personal data, so it never enters the audit log.
        summary={
            "via": via.value,
            "previous": None if previous is None else previous.value,
            "category": classification.category.value,
        },
        ip_address=ip_address,
    )
    detail = _detail_of(db, actor, _load_row(db, actor, reply_id))
    return HandleOutcome(detail=detail, send_alert=send_alert)


def relabel(
    db: Session,
    actor: User,
    reply_id: uuid.UUID,
    category: ReplyCategory,
    *,
    ip_address: str | None = None,
) -> ReplyDetail:
    """Give an unclear or unclassified reply one of the six real categories (D-094, D-105).

    Re-runs the reply actions for the new category (stop the sequence, opt out) idempotently
    through `apply_manual_label`. The caller commits.

    Raises:
        InvalidManualLabelError: `category` is unclear, unclassified or other.
        ReplyAlreadyHandledError: The reply is handled and may not change any more.
        ReplyNotFoundError: No such reply, or the actor is neither campaign nor lead owner.
        ReplyNotRelabelableError: The reply already has a real category (M6-A7 decision 3).
    """
    if category in (*NEEDS_ATTENTION_CATEGORIES, ReplyCategory.OTHER):
        raise InvalidManualLabelError(category.value)
    row = _lock_actionable(db, actor, reply_id)
    previous: ReplyClassification = row[1]
    if previous.handled_at is not None:
        raise ReplyAlreadyHandledError
    if previous.category not in NEEDS_ATTENTION_CATEGORIES:
        raise ReplyNotRelabelableError
    previous_category = previous.category
    apply_manual_label(db, actor, row[0], category)
    record(
        db,
        action=AuditAction.REPLY_RELABELED,
        actor_user_id=actor.id,
        object_type="reply",
        object_id=str(reply_id),
        summary={"previous": previous_category.value, "category": category.value},
        ip_address=ip_address,
    )
    return _detail_of(db, actor, _load_row(db, actor, reply_id))


def simulate(
    db: Session,
    actor: User,
    message_id: uuid.UUID,
    body: str,
    subject: str | None,
    *,
    ip_address: str | None = None,
) -> uuid.UUID:
    """Store a fake reply to one sent email through the normal intake (mock sender only).

    Triage is not run here: the route queues it after the commit, like a polled reply (M6-A7
    decision 4). The caller commits.

    Args:
        db: Session of the request.
        actor: The admin simulating (the route enforces SIMULATE_REPLY).
        message_id: The Outbox queue row to answer (as in /outbox).
        body: The reply text.
        subject: Reply subject; defaults to "Re: " plus the email's subject.

    Returns:
        The stored inbound message id.

    Raises:
        SimulationTargetNotFoundError: No such queue row.
        SimulationNotSentError: The email was not sent yet.
        SimulationNotAllowedError: The sender is not the MockSender.
        SimulationNotStoredError: The reply was not stored as a new reply.
    """
    queue_row = db.get(OutreachMessage, message_id)
    if queue_row is None:
        raise SimulationTargetNotFoundError("Outbox email not found")
    copy_id = db.scalar(
        select(OutboxMessage.id).where(OutboxMessage.outreach_message_id == queue_row.id)
    )
    if copy_id is None:
        raise SimulationNotSentError
    candidate = build_simulated_candidate(db, copy_id, body, subject)
    result = ingest_candidate(db, candidate)
    if result.kind is not IngestKind.STORED or result.inbound is None:
        raise SimulationNotStoredError
    record(
        db,
        action=AuditAction.REPLY_SIMULATED,
        actor_user_id=actor.id,
        object_type="reply",
        object_id=str(result.inbound.id),
        summary={"message_id": str(message_id)},
        ip_address=ip_address,
    )
    return result.inbound.id
