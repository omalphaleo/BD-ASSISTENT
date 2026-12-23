"""Tests of the poll service and the stored-reply triage service on a real PostgreSQL (M6-A6).

Needed because the poller is where mail enters the pipeline: matched replies must be stored once,
unrelated mail never stored (D-016), the D-080 unsubscribe email must opt out by rule, the sweep
must find replies a crash left untriaged, and a retried triage must change nothing. The mail
source and the AI provider are fakes; data is synthetic.
"""

from datetime import timedelta

import pytest
from factories.mail import (
    SentSequence,
    make_bounce_record,
    make_inbound_message,
    make_outbox_message,
    make_reply_classification,
    make_sent_sequence,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.fake_classifier import fake_classifier
from app.compliance.models import OptOut, OptOutSource
from app.config import get_settings
from app.core.clock import now
from app.mail.models import InboundMessage, ReplyCategory, ReplyClassification
from app.mail.poller import UNTRIAGED_SWEEP_WINDOW, poll_mailbox, triage_stored_reply
from app.mail.rendering import UNSUBSCRIBE_BODY
from app.mail.reply_contracts import InboundCandidate
from app.outreach.models import Mailbox, OutreachMessageStatus


class ListSource:
    """Stands in for a MailSource: returns the candidates it was given on every poll."""

    def __init__(self, *candidates: InboundCandidate) -> None:
        self._candidates = list(candidates)

    def poll(self, mailbox: Mailbox) -> list[InboundCandidate]:
        """Return the same mail each time, like a source that re-reports an unread message."""
        return list(self._candidates)


def _reply_candidate(
    sequence: SentSequence, message_id: str = "<r1@acme.example>"
) -> InboundCandidate:
    """A reply that matches the sequence's thread by its match token."""
    return InboundCandidate(
        mailbox_id=sequence.thread.mailbox_id,
        internet_message_id=message_id,
        from_address=sequence.address,
        subject="Re: hello",
        body_text="Sounds interesting, tell me more.",
        received_at=now(),
        match_token=sequence.thread.match_token,
    )


def _mailbox(db: Session, sequence: SentSequence) -> Mailbox:
    """The mailbox the sequence's thread belongs to."""
    mailbox = db.get(Mailbox, sequence.thread.mailbox_id)
    assert mailbox is not None
    return mailbox


def _count(db: Session, model: type) -> int:
    """Row count of a model."""
    return db.scalar(select(func.count()).select_from(model)) or 0


def test_a_matched_reply_is_stored_once_and_waits_for_triage(db_session: Session) -> None:
    """First poll stores the reply and lists it; the repeat poll stores nothing new."""
    sequence = make_sent_sequence(db_session)
    source = ListSource(_reply_candidate(sequence))
    first = poll_mailbox(db_session, _mailbox(db_session, sequence), source)
    second = poll_mailbox(db_session, _mailbox(db_session, sequence), source)
    assert (first.stored, first.duplicates) == (1, 0)
    assert (second.stored, second.duplicates) == (0, 1)
    assert _count(db_session, InboundMessage) == 1
    assert first.pending_triage == second.pending_triage
    assert len(first.pending_triage) == 1


def test_unmatched_mail_is_dropped_and_never_stored(db_session: Session) -> None:
    """A message that matches no thread and is no unsubscribe request leaves no row (D-016)."""
    sequence = make_sent_sequence(db_session)
    stranger = InboundCandidate(
        mailbox_id=sequence.thread.mailbox_id,
        internet_message_id="<other@nowhere.example>",
        from_address="someone@nowhere.example",
        subject="Newsletter",
        body_text="Buy now",
        received_at=now(),
    )
    result = poll_mailbox(db_session, _mailbox(db_session, sequence), ListSource(stranger))
    assert result.unmatched == 1 and result.stored == 0
    assert _count(db_session, InboundMessage) == 0
    assert result.pending_triage == ()


def test_the_unsubscribe_exception_opts_out_by_rule_and_shows_one_inbox_entry(
    db_session: Session,
) -> None:
    """D-080: subject "Unsubscribe" from an emailed address matching no thread opts it out."""
    sequence = make_sent_sequence(db_session)
    make_outbox_message(db_session, message=sequence.messages[0], to_address=sequence.address)
    request = InboundCandidate(
        mailbox_id=sequence.thread.mailbox_id,
        internet_message_id="<unsub@acme.example>",
        from_address=sequence.address,
        subject="Unsubscribe",
        body_text="",
        received_at=now(),
    )
    result = poll_mailbox(db_session, _mailbox(db_session, sequence), ListSource(request))
    assert result.unsubscribe_exceptions == 1
    assert _count(db_session, InboundMessage) == 1
    assert db_session.scalars(select(OptOut.email_normalized)).all() == [sequence.address]


@pytest.mark.parametrize(
    "body",
    [
        UNSUBSCRIBE_BODY,
        "someone.else@acme.example",  # already-sent emails put an address in the body
    ],
)
def test_a_new_unsubscribe_email_opts_out_the_sender_and_stops_follow_ups(
    db_session: Session, body: str
) -> None:
    """New thread, no Outbox copy: the From address (any case) is opted out, never one in the
    body, and its waiting follow-ups are cancelled."""
    sequence = make_sent_sequence(db_session)
    request = InboundCandidate(
        mailbox_id=sequence.thread.mailbox_id,
        internet_message_id="<unsub-new@acme.example>",
        from_address=sequence.address.upper(),
        subject="Unsubscribe",
        body_text=body,
        received_at=now(),
        conversation_id="a-new-conversation",
    )
    result = poll_mailbox(db_session, _mailbox(db_session, sequence), ListSource(request))
    assert result.unsubscribe_exceptions == 1 and result.stored == 0
    opt_out = db_session.scalars(select(OptOut)).one()
    assert opt_out.email_normalized == sequence.address
    assert opt_out.source is OptOutSource.REPLY
    assert [m.status for m in sequence.messages[1:]] == [OutreachMessageStatus.CANCELLED] * 2


def test_an_unusable_sender_on_the_unsubscribe_exception_does_not_break_the_poll(
    db_session: Session,
) -> None:
    """A malformed sender address is skipped; a valid reply in the same poll is still stored."""
    sequence = make_sent_sequence(db_session)
    make_outbox_message(db_session, message=sequence.messages[0], to_address="not-an-email")
    broken = InboundCandidate(
        mailbox_id=sequence.thread.mailbox_id,
        internet_message_id="<broken@acme.example>",
        from_address="not-an-email",
        subject="Unsubscribe",
        body_text="",
        received_at=now(),
    )
    source = ListSource(broken, _reply_candidate(sequence))
    result = poll_mailbox(db_session, _mailbox(db_session, sequence), source)
    assert result.unsubscribe_exceptions == 1 and result.stored == 1
    assert _count(db_session, OptOut) == 0


def test_the_sweep_lists_only_recent_untriaged_replies_of_this_mailbox(
    db_session: Session,
) -> None:
    """Untriaged and recent: listed. Classified, bounced, older than 7 days, other mailbox: not."""
    sequence = make_sent_sequence(db_session)
    thread = sequence.thread
    waiting = make_inbound_message(db_session, thread=thread)
    classified = make_inbound_message(db_session, thread=thread)
    make_reply_classification(db_session, inbound=classified)
    bounced = make_inbound_message(db_session, thread=thread)
    make_bounce_record(db_session, inbound=bounced)
    make_inbound_message(
        db_session, thread=thread, created_at=now() - UNTRIAGED_SWEEP_WINDOW - timedelta(hours=1)
    )
    make_inbound_message(db_session)  # a reply on another mailbox
    result = poll_mailbox(db_session, _mailbox(db_session, sequence), ListSource())
    assert result.pending_triage == (waiting.id,)


def test_triage_stored_reply_classifies_applies_effects_and_is_retry_safe(
    db_session: Session,
) -> None:
    """An interested reply stops the sequence; running the job again changes nothing."""
    sequence = make_sent_sequence(db_session)
    inbound = make_inbound_message(db_session, thread=sequence.thread, body_text="Yes please")
    settings = get_settings().model_copy(update={"ai_max_retries": 0})
    provider = fake_classifier("interested", 0.95)
    first = triage_stored_reply(db_session, inbound.id, provider=provider, settings=settings)
    second = triage_stored_reply(db_session, inbound.id, provider=provider, settings=settings)
    assert first is not None and second is not None
    assert first.category is ReplyCategory.INTERESTED and first.stopped_sequence is True
    assert second.category is ReplyCategory.INTERESTED
    assert _count(db_session, ReplyClassification) == 1
    assert len(provider.calls) == 1  # the retry reads the stored result, no second AI call


def test_triage_without_a_provider_is_unclassified_and_needs_the_rep(db_session: Session) -> None:
    """AI off (provider None): the reply becomes unclassified and asks for rep attention (D-094)."""
    sequence = make_sent_sequence(db_session)
    inbound = make_inbound_message(db_session, thread=sequence.thread, body_text="Hmm")
    outcome = triage_stored_reply(db_session, inbound.id, provider=None, settings=get_settings())
    assert outcome is not None
    assert outcome.category is ReplyCategory.UNCLASSIFIED and outcome.needs_rep_attention is True


def test_triage_of_a_missing_reply_returns_none(db_session: Session) -> None:
    """A reply erased before the job ran (erase-person) is skipped, not an error."""
    import uuid

    assert (
        triage_stored_reply(db_session, uuid.uuid4(), provider=None, settings=get_settings())
        is None
    )
