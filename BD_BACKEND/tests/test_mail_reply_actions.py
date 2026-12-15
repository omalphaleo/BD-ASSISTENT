"""Tests of reply actions on a real PostgreSQL (M6-A5, D-082, D-093, D-094, D-080).

Needed because this is where a reply changes behaviour: out-of-office is only recorded and the
sequence continues, every other category cancels the later steps (never the sent one), an
unsubscribe opts the sender out, unclear and unclassified replies flag the rep, `replied_at` keeps
repliers out of new campaigns, and a retried job or a relabel never duplicates history. Data is
synthetic; the AI is not involved because actions only read a stored classification.
"""

from datetime import timedelta

import pytest
from factories.core import make_user
from factories.mail import (
    SentSequence,
    make_bounce_record,
    make_inbound_message,
    make_reply_classification,
    make_sent_sequence,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.services import AuditAction
from app.campaigns.models import CampaignStatus
from app.compliance.models import OptOut, OptOutSource
from app.core.clock import now
from app.leads.models import LeadEvent, Touch, TouchDirection, TouchStatus
from app.mail.models import (
    BounceKind,
    ClassificationMethod,
    InboundMessage,
    ReplyCategory,
    ReplyClassification,
)
from app.mail.reply_actions import (
    InvalidManualLabelError,
    apply_manual_label,
    apply_reply_outcome,
    apply_unsubscribe_exception,
)
from app.mail.reply_contracts import InboundCandidate, ReplyOutcome
from app.mail.triage import TriageResult
from app.outreach.models import OutreachMessageStatus

STOPPING = [
    ReplyCategory.INTERESTED,
    ReplyCategory.NOT_NOW,
    ReplyCategory.NOT_INTERESTED,
    ReplyCategory.WRONG_PERSON,
    ReplyCategory.UNSUBSCRIBE,
    ReplyCategory.UNCLEAR,
    ReplyCategory.UNCLASSIFIED,
]


def _count(db: Session, model: type) -> int:
    """Number of rows of a model."""
    return db.scalar(select(func.count()).select_from(model)) or 0


def _audit_count(db: Session, action: AuditAction) -> int:
    """Number of audit rows of one action."""
    return (
        db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == action.value))
        or 0
    )


def _reply(
    db: Session, sequence: SentSequence, category: ReplyCategory
) -> tuple[InboundMessage, ReplyClassification]:
    """A stored reply from the prospect's address with a classification of the given category."""
    inbound = make_inbound_message(
        db, thread=sequence.thread, from_address=sequence.address, received_at=now()
    )
    method = (
        ClassificationMethod.RULE
        if category is ReplyCategory.UNSUBSCRIBE
        else ClassificationMethod.AI
    )
    classification = make_reply_classification(
        db, inbound=inbound, category=category, method=method
    )
    return inbound, classification


def _apply(
    db: Session, inbound: InboundMessage, classification: ReplyClassification
) -> ReplyOutcome:
    """Run the actions for a stored classification, as the triage job does."""
    return apply_reply_outcome(db, inbound, TriageResult(classification=classification))


@pytest.mark.parametrize("category", STOPPING)
def test_every_category_but_out_of_office_stops_the_sequence(
    db_session: Session, category: ReplyCategory
) -> None:
    """Later steps are cancelled, the sent step stays sent, the campaign completes (D-093)."""
    sequence = make_sent_sequence(db_session)
    inbound, classification = _reply(db_session, sequence, category)
    outcome = _apply(db_session, inbound, classification)
    first, second, third = sequence.messages
    assert first.status is OutreachMessageStatus.SENT
    assert second.status is OutreachMessageStatus.CANCELLED
    assert third.status is OutreachMessageStatus.CANCELLED
    assert sequence.campaign.status is CampaignStatus.COMPLETED
    assert outcome.stopped_sequence is True
    assert outcome.category is category and outcome.inbound_message_id == inbound.id
    assert outcome.needs_rep_attention is (
        category in (ReplyCategory.UNCLEAR, ReplyCategory.UNCLASSIFIED)
    )
    assert outcome.opted_out is (category is ReplyCategory.UNSUBSCRIBE)
    assert _audit_count(db_session, AuditAction.REPLY_SEQUENCE_STOPPED) == 1


def test_out_of_office_is_recorded_and_the_sequence_continues(db_session: Session) -> None:
    """Out-of-office: follow-ups stay planned, no replied_at, no stop audit, history written."""
    sequence = make_sent_sequence(db_session)
    inbound, classification = _reply(db_session, sequence, ReplyCategory.OUT_OF_OFFICE)
    outcome = _apply(db_session, inbound, classification)
    assert [m.status for m in sequence.messages[1:]] == [OutreachMessageStatus.PLANNED] * 2
    assert sequence.campaign.status is CampaignStatus.RUNNING
    assert sequence.person.replied_at is None
    assert outcome.stopped_sequence is False and outcome.needs_rep_attention is False
    assert _audit_count(db_session, AuditAction.REPLY_SEQUENCE_STOPPED) == 0
    assert _count(db_session, Touch) == 1 and _count(db_session, LeadEvent) == 1


def test_reply_writes_an_inbound_touch_and_a_timeline_event(db_session: Session) -> None:
    """The reply is an inbound, replied Touch for the campaign owner plus a reply.received event."""
    sequence = make_sent_sequence(db_session)
    inbound, classification = _reply(db_session, sequence, ReplyCategory.INTERESTED)
    _apply(db_session, inbound, classification)
    touch = db_session.scalars(select(Touch)).one()
    assert touch.direction is TouchDirection.INBOUND and touch.status is TouchStatus.REPLIED
    assert touch.rep_id == sequence.campaign.owner_id and touch.person_id == sequence.person.id
    assert touch.outreach_message_id == sequence.messages[0].id
    event = db_session.scalars(select(LeadEvent)).one()
    assert event.event_type == "reply.received"
    assert event.detail == {"inbound_message_id": str(inbound.id), "category": "interested"}


def test_reply_sets_replied_at_and_the_latest_time_wins(db_session: Session) -> None:
    """replied_at becomes the reply time (decision 3); an older reply never moves it back."""
    sequence = make_sent_sequence(db_session)
    later, later_cls = _reply(db_session, sequence, ReplyCategory.NOT_NOW)
    _apply(db_session, later, later_cls)
    earlier = make_inbound_message(
        db_session,
        thread=sequence.thread,
        from_address=sequence.address,
        received_at=later.received_at - timedelta(hours=2),
    )
    earlier_cls = make_reply_classification(db_session, inbound=earlier)
    _apply(db_session, earlier, earlier_cls)
    assert sequence.person.replied_at == later.received_at


def test_unsubscribe_reply_opts_the_sender_out_by_source_reply(db_session: Session) -> None:
    """An unsubscribe reply creates one opt-out with source `reply` and no human actor."""
    sequence = make_sent_sequence(db_session)
    inbound, classification = _reply(db_session, sequence, ReplyCategory.UNSUBSCRIBE)
    outcome = _apply(db_session, inbound, classification)
    opt_out = db_session.scalars(select(OptOut)).one()
    assert opt_out.email_normalized == sequence.address
    assert opt_out.source is OptOutSource.REPLY and opt_out.created_by is None
    assert outcome.opted_out is True


def test_unsubscribe_cancels_the_waiting_emails_of_other_campaigns(db_session: Session) -> None:
    """A waiting email to the same address in another sequence is cancelled too (FR6)."""
    sequence = make_sent_sequence(db_session)
    other = make_sent_sequence(db_session)
    waiting = other.messages[1]
    waiting.person_email_id = sequence.messages[0].person_email_id
    db_session.flush()
    inbound, classification = _reply(db_session, sequence, ReplyCategory.UNSUBSCRIBE)
    _apply(db_session, inbound, classification)
    assert waiting.status is OutreachMessageStatus.CANCELLED


def test_running_the_actions_twice_duplicates_nothing(db_session: Session) -> None:
    """A retried job adds no second Touch, event, audit row or opt-out."""
    sequence = make_sent_sequence(db_session)
    inbound, classification = _reply(db_session, sequence, ReplyCategory.UNSUBSCRIBE)
    _apply(db_session, inbound, classification)
    _apply(db_session, inbound, classification)
    assert _count(db_session, Touch) == 1 and _count(db_session, LeadEvent) == 1
    assert _count(db_session, OptOut) == 1
    assert _audit_count(db_session, AuditAction.REPLY_SEQUENCE_STOPPED) == 1


def test_reply_after_an_existing_opt_out_is_stored_and_changes_nothing_more(
    db_session: Session,
) -> None:
    """Decision 9: a reply from an opted-out address is recorded, with no second opt-out."""
    sequence = make_sent_sequence(db_session)
    first, first_cls = _reply(db_session, sequence, ReplyCategory.UNSUBSCRIBE)
    _apply(db_session, first, first_cls)
    second, second_cls = _reply(db_session, sequence, ReplyCategory.NOT_INTERESTED)
    outcome = _apply(db_session, second, second_cls)
    assert outcome.stopped_sequence is True
    assert _count(db_session, OptOut) == 1 and _count(db_session, Touch) == 2


def test_reply_after_the_campaign_completed_is_recorded_without_new_sends(
    db_session: Session,
) -> None:
    """Decision 9: with nothing left to send the reply is still recorded and cancels nothing."""
    sequence = make_sent_sequence(db_session)
    for message in sequence.messages[1:]:
        message.status = OutreachMessageStatus.CANCELLED
    sequence.campaign.status = CampaignStatus.COMPLETED
    inbound, classification = _reply(db_session, sequence, ReplyCategory.INTERESTED)
    outcome = _apply(db_session, inbound, classification)
    assert outcome.stopped_sequence is True
    assert sequence.campaign.status is CampaignStatus.COMPLETED
    assert _count(db_session, Touch) == 1


@pytest.mark.parametrize(
    ("kind", "stopped"), [(BounceKind.PERMANENT, True), (BounceKind.TEMPORARY, False)]
)
def test_bounce_outcome_has_no_category(
    db_session: Session, kind: BounceKind, stopped: bool
) -> None:
    """A bounce returns category None; only a permanent one reports the sequence stopped."""
    sequence = make_sent_sequence(db_session)
    inbound = make_inbound_message(db_session, thread=sequence.thread)
    bounce = make_bounce_record(db_session, inbound=inbound, kind=kind)
    outcome = apply_reply_outcome(db_session, inbound, TriageResult(bounce=bounce))
    assert outcome.category is None and outcome.method is None and outcome.bounce is kind
    assert outcome.stopped_sequence is stopped and outcome.needs_rep_attention is False
    assert _count(db_session, Touch) == 0 and sequence.person.replied_at is None


def test_unsubscribe_exception_opts_out_cancels_and_marks_replied(db_session: Session) -> None:
    """D-080: the sender is opted out, waiting emails cancelled, the lead marked replied."""
    sequence = make_sent_sequence(db_session)
    candidate = InboundCandidate(
        mailbox_id=sequence.thread.mailbox_id,
        internet_message_id="<new-1@them.example>",
        from_address=sequence.address.upper(),
        subject="Unsubscribe",
        body_text="",
        received_at=now(),
    )
    outcome = apply_unsubscribe_exception(db_session, candidate)
    assert outcome.inbound_message_id is None and outcome.opted_out is True
    assert outcome.stopped_sequence is True
    assert db_session.scalars(select(OptOut)).one().email_normalized == sequence.address
    assert [m.status for m in sequence.messages[1:]] == [OutreachMessageStatus.CANCELLED] * 2
    assert sequence.person.replied_at == candidate.received_at
    assert _count(db_session, InboundMessage) == 0
    assert _audit_count(db_session, AuditAction.OPT_OUT_ADDED) == 1


def test_unsubscribe_exception_for_an_unknown_address_only_opts_out(db_session: Session) -> None:
    """A sender with no lead record is opted out; nothing is cancelled and no stop is reported."""
    sequence = make_sent_sequence(db_session)
    candidate = InboundCandidate(
        mailbox_id=sequence.thread.mailbox_id,
        internet_message_id="<new-2@them.example>",
        from_address="someone.else@nowhere.example",
        subject="Unsubscribe",
        body_text="",
        received_at=now(),
    )
    outcome = apply_unsubscribe_exception(db_session, candidate)
    assert outcome.opted_out is True and outcome.stopped_sequence is False
    assert sequence.messages[1].status is OutreachMessageStatus.PLANNED


def test_relabel_unclear_to_interested_is_manual_and_clears_the_ai_guess(
    db_session: Session,
) -> None:
    """Relabel: method manual, confidence and model cleared, one relabel event by the actor."""
    sequence = make_sent_sequence(db_session)
    inbound, classification = _reply(db_session, sequence, ReplyCategory.UNCLEAR)
    _apply(db_session, inbound, classification)
    rep = make_user(db_session)
    outcome = apply_manual_label(db_session, rep, inbound, ReplyCategory.INTERESTED)
    assert classification.category is ReplyCategory.INTERESTED
    assert classification.method is ClassificationMethod.MANUAL
    assert classification.confidence is None and classification.model_name is None
    assert outcome.needs_rep_attention is False and outcome.stopped_sequence is True
    event = db_session.scalars(
        select(LeadEvent).where(LeadEvent.event_type == "reply.relabeled")
    ).one()
    assert event.actor_id == rep.id and event.detail["previous"] == "unclear"
    # The sequence was already stopped by the unclear reply: no second stop audit.
    assert _audit_count(db_session, AuditAction.REPLY_SEQUENCE_STOPPED) == 1


def test_relabeling_to_the_same_category_twice_adds_one_event(db_session: Session) -> None:
    """Repeating a label is idempotent: one relabel event, one Touch, one reply.received."""
    sequence = make_sent_sequence(db_session)
    inbound, classification = _reply(db_session, sequence, ReplyCategory.UNCLEAR)
    _apply(db_session, inbound, classification)
    rep = make_user(db_session)
    apply_manual_label(db_session, rep, inbound, ReplyCategory.NOT_NOW)
    apply_manual_label(db_session, rep, inbound, ReplyCategory.NOT_NOW)
    relabels = db_session.scalar(
        select(func.count()).select_from(LeadEvent).where(LeadEvent.event_type == "reply.relabeled")
    )
    assert relabels == 1 and _count(db_session, Touch) == 1


def test_relabel_unclear_to_unsubscribe_opts_out(db_session: Session) -> None:
    """Decision 8: relabeling to a stopping category re-runs its actions, including the opt-out."""
    sequence = make_sent_sequence(db_session)
    inbound, classification = _reply(db_session, sequence, ReplyCategory.UNCLEAR)
    _apply(db_session, inbound, classification)
    outcome = apply_manual_label(
        db_session, make_user(db_session), inbound, ReplyCategory.UNSUBSCRIBE
    )
    assert outcome.opted_out is True
    assert db_session.scalars(select(OptOut)).one().email_normalized == sequence.address


def test_relabel_to_out_of_office_records_only_and_keeps_the_sequence_stopped(
    db_session: Session,
) -> None:
    """Decision 6: cancelled steps are not restored; the label and an event are recorded."""
    sequence = make_sent_sequence(db_session)
    inbound, classification = _reply(db_session, sequence, ReplyCategory.UNCLEAR)
    _apply(db_session, inbound, classification)
    outcome = apply_manual_label(
        db_session, make_user(db_session), inbound, ReplyCategory.OUT_OF_OFFICE
    )
    assert classification.category is ReplyCategory.OUT_OF_OFFICE
    assert outcome.stopped_sequence is False
    assert sequence.messages[1].status is OutreachMessageStatus.CANCELLED


def test_relabel_from_out_of_office_to_a_stopping_category_stops_and_audits(
    db_session: Session,
) -> None:
    """A reply first read as out-of-office, relabeled "not interested", stops the sequence."""
    sequence = make_sent_sequence(db_session)
    inbound, classification = _reply(db_session, sequence, ReplyCategory.OUT_OF_OFFICE)
    _apply(db_session, inbound, classification)
    apply_manual_label(db_session, make_user(db_session), inbound, ReplyCategory.NOT_INTERESTED)
    assert sequence.messages[1].status is OutreachMessageStatus.CANCELLED
    assert sequence.person.replied_at == inbound.received_at
    assert _audit_count(db_session, AuditAction.REPLY_SEQUENCE_STOPPED) == 1


@pytest.mark.parametrize("category", [ReplyCategory.UNCLEAR, ReplyCategory.UNCLASSIFIED])
def test_a_rep_cannot_label_a_reply_with_an_app_fallback(
    db_session: Session, category: ReplyCategory
) -> None:
    """ "unclear" and "unclassified" are set only by the app: labeling with them raises."""
    sequence = make_sent_sequence(db_session)
    inbound, _ = _reply(db_session, sequence, ReplyCategory.INTERESTED)
    with pytest.raises(InvalidManualLabelError):
        apply_manual_label(db_session, make_user(db_session), inbound, category)


def test_audit_summaries_hold_no_address_or_reply_text(db_session: Session) -> None:
    """The stop audit names ids and the category only, never the address or the reply body."""
    sequence = make_sent_sequence(db_session)
    inbound, classification = _reply(db_session, sequence, ReplyCategory.UNSUBSCRIBE)
    _apply(db_session, inbound, classification)
    rows = db_session.scalars(
        select(AuditLog).where(
            AuditLog.action.in_(
                [AuditAction.REPLY_SEQUENCE_STOPPED.value, AuditAction.OPT_OUT_ADDED.value]
            )
        )
    ).all()
    assert rows
    assert all(sequence.address not in str(row.summary) for row in rows)
