"""Tests of showing an "Unsubscribe" email in the Inbox (T-676), on a real PostgreSQL.

Needed because that email opts a person out: the opt-out must be saved whatever happens to the
Inbox entry, the entry must appear once, only for the right lead and only to reps who may see
them, without any AI call, SLA reminder or backfill. The mail source is a fake; data is synthetic.
"""

from collections.abc import Iterator
from datetime import timedelta

import pytest
from csrf_client import CsrfTestClient
from factories.compliance import make_opt_out
from factories.core import make_user
from factories.mail import SentSequence, make_outbox_message, make_sent_sequence
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.fake_classifier import fake_classifier
from app.compliance.models import OptOut
from app.config import get_settings
from app.core import services
from app.core.clock import now
from app.core.models import User
from app.db import get_session
from app.leads.models import Person
from app.mail import poller
from app.mail.models import (
    ClassificationMethod,
    InboundMessage,
    ReplyCategory,
    ReplyClassification,
)
from app.mail.reply_contracts import InboundCandidate
from app.main import app as real_app

# unsubscribe_alerts is imported so its alert handler is registered when this file runs alone.
from app.notifications import dashboard, reply_alerts, sla, unsubscribe_alerts  # noqa: F401
from app.notifications.models import Notification, NotificationType, SlaReminder
from app.outreach.models import Mailbox, OutreachMessageStatus

BODY = "I am not interested. Please unsubscribe me from future emails."


class ListSource:
    """Stands in for a MailSource: returns the same candidates on every poll."""

    def __init__(self, *candidates: InboundCandidate) -> None:
        self._candidates = list(candidates)

    def poll(self, mailbox: Mailbox) -> list[InboundCandidate]:
        """Return the mail again, like a resync."""
        return list(self._candidates)


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app on the test's session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def _request(sequence: SentSequence, **changes: object) -> InboundCandidate:
    """A new "Unsubscribe" email from the lead, outside any thread."""
    fields: dict[str, object] = {
        "mailbox_id": sequence.thread.mailbox_id,
        "internet_message_id": "<unsub@acme.example>",
        "from_address": sequence.address,
        "subject": "Unsubscribe",
        "body_text": BODY,
        "received_at": now(),
    }
    return InboundCandidate(**{**fields, **changes})


def _poll(db: Session, sequence: SentSequence, *mail: InboundCandidate) -> poller.PollResult:
    """Poll the sequence's mailbox once with the given mail."""
    mailbox = db.get(Mailbox, sequence.thread.mailbox_id)
    assert mailbox is not None
    return poller.poll_mailbox(db, mailbox, ListSource(*mail))


def _count(db: Session, model: type) -> int:
    """How many rows the table has."""
    return db.scalar(select(func.count()).select_from(model)) or 0


def _client(db: Session, app: FastAPI, user: User) -> TestClient:
    """A client signed in as the user."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(db, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _owner(db: Session, sequence: SentSequence) -> User:
    """The campaign's owning rep."""
    owner = db.get(User, sequence.campaign.owner_id)
    assert owner is not None
    return owner


def test_the_email_appears_in_the_inbox_opted_out_and_handled(
    db_session: Session, app: FastAPI
) -> None:
    """Result by rule, lead name and text shown, original email included, nothing to do."""
    sequence = make_sent_sequence(db_session)
    make_outbox_message(
        db_session, message=sequence.messages[0], subject="Hello", body_text="Our email"
    )

    result = _poll(db_session, sequence, _request(sequence))

    [reply_id] = result.new_unsubscribes
    assert result.pending_triage == ()  # nothing is left for the AI
    classification = db_session.scalars(select(ReplyClassification)).one()
    assert classification.category is ReplyCategory.UNSUBSCRIBE
    assert classification.method is ClassificationMethod.RULE
    assert classification.handled_at is not None and classification.handled_by is None
    client = _client(db_session, app, _owner(db_session, sequence))
    detail = client.get(f"/replies/{reply_id}").json()
    person = db_session.get(Person, sequence.person.id)
    assert person.first_name in detail["lead_name"]
    assert detail["auto_opted_out"] is True
    assert [e["text_body"] for e in detail["thread"]] == ["Our email", BODY]
    assert {m.status for m in sequence.messages[1:]} == {OutreachMessageStatus.CANCELLED}


def test_without_a_stored_copy_the_original_is_rebuilt_from_the_draft(
    db_session: Session, app: FastAPI
) -> None:
    """Real sends keep no copy: the sent draft is shown as the original email."""
    sequence = make_sent_sequence(db_session)

    [reply_id] = _poll(db_session, sequence, _request(sequence)).new_unsubscribes

    client = _client(db_session, app, _owner(db_session, sequence))
    thread = client.get(f"/replies/{reply_id}").json()["thread"]
    assert [entry["direction"] for entry in thread] == ["outbound", "inbound"]


def test_the_opt_out_is_saved_when_the_inbox_entry_fails(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure while showing the email keeps the opt-out and leaves no half entry."""
    sequence = make_sent_sequence(db_session)

    def fail(*args: object) -> None:
        raise RuntimeError("inbox unavailable")

    monkeypatch.setattr(poller, "store_unsubscribe_in_inbox", fail)

    result = _poll(db_session, sequence, _request(sequence))

    assert result.new_unsubscribes == ()
    assert db_session.scalars(select(OptOut.email_normalized)).all() == [sequence.address]
    assert _count(db_session, InboundMessage) == 0


def test_no_sent_email_means_no_entry(db_session: Session) -> None:
    """A lead this mailbox never emailed is opted out as before and not shown."""
    sequence = make_sent_sequence(db_session)
    sequence.messages[0].status = OutreachMessageStatus.CANCELLED
    make_outbox_message(db_session, message=sequence.messages[0], to_address=sequence.address)

    result = _poll(db_session, sequence, _request(sequence))

    assert result.unsubscribe_exceptions == 1 and result.new_unsubscribes == ()
    assert _count(db_session, OptOut) == 1
    assert _count(db_session, InboundMessage) == 0


def test_an_unknown_sender_keeps_the_unmatched_alert(db_session: Session) -> None:
    """A sender matching nobody, read twice: no opt-out, no entry, one alert to the owner."""
    sequence = make_sent_sequence(db_session)
    # The factory's thread mailbox is shared and there is no admin, so nobody could be alerted.
    owner = make_user(db_session)  # a new user: the campaign's rep already has a mailbox
    mailbox = db_session.get(Mailbox, sequence.thread.mailbox_id)
    assert mailbox is not None
    mailbox.owner_id = owner.id
    db_session.flush()
    mail = _request(sequence, from_address="stranger@other.example")

    _poll(db_session, sequence, mail)
    _poll(db_session, sequence, mail)

    alerts = db_session.execute(select(Notification.type, Notification.user_id)).all()
    assert alerts == [(NotificationType.UNMATCHED_UNSUBSCRIBE, owner.id)]
    assert _count(db_session, InboundMessage) == 0
    assert _count(db_session, OptOut) == 0


@pytest.mark.parametrize("subject", ["Unsubscribe", "Re: Hello"])
def test_both_subjects_end_as_one_automatic_entry(db_session: Session, subject: str) -> None:
    """A new "Unsubscribe" email and a threaded "Re:" reply asking the same behave alike."""
    sequence = make_sent_sequence(db_session)
    threaded = {"match_token": sequence.thread.match_token} if subject != "Unsubscribe" else {}
    result = _poll(db_session, sequence, _request(sequence, subject=subject, **threaded))
    for reply_id in result.pending_triage:
        poller.triage_stored_reply(
            db_session, reply_id, provider=fake_classifier("interested"), settings=get_settings()
        )

    classification = db_session.scalars(select(ReplyClassification)).one()
    assert classification.method is ClassificationMethod.RULE
    assert classification.handled_at is not None and classification.handled_by is None


def test_reading_the_same_email_twice_changes_nothing(db_session: Session) -> None:
    """One entry, one opt-out, one alert for each owner and no SLA clock."""
    sequence = make_sent_sequence(db_session)
    request = _request(sequence)

    [reply_id] = _poll(db_session, sequence, request).new_unsubscribes
    second = _poll(db_session, sequence, request)
    for _ in range(2):
        reply_alerts.notify_new_reply(db_session, reply_id)
        assert sla.start_sla(db_session, reply_id) is False

    assert second.new_unsubscribes == ()
    assert _count(db_session, InboundMessage) == 1
    assert _count(db_session, OptOut) == 1
    alerts = db_session.scalars(
        select(Notification.user_id).where(Notification.inbound_message_id == reply_id)
    ).all()
    assert alerts and len(alerts) == len(set(alerts))  # each owner is told once
    assert _count(db_session, SlaReminder) == 0


def test_an_old_email_read_again_is_not_backfilled(db_session: Session) -> None:
    """An email already acted on before (its opt-out is newer than it) stays out of the Inbox."""
    sequence = make_sent_sequence(db_session)
    make_opt_out(db_session, email_normalized=sequence.address)

    result = _poll(
        db_session, sequence, _request(sequence, received_at=now() - timedelta(hours=1))
    )

    assert result.new_unsubscribes == ()
    assert _count(db_session, InboundMessage) == 0


def test_only_reps_who_may_see_the_lead_see_it(db_session: Session, app: FastAPI) -> None:
    """The campaign owner sees the entry; an unrelated rep neither lists nor opens it."""
    sequence = make_sent_sequence(db_session)
    [reply_id] = _poll(db_session, sequence, _request(sequence)).new_unsubscribes

    stranger = _client(db_session, app, make_user(db_session))

    assert _client(db_session, app, _owner(db_session, sequence)).get("/replies").json()[
        "total"
    ] == 1
    assert stranger.get("/replies").json()["total"] == 0
    assert stranger.get(f"/replies/{reply_id}").status_code == 404


def test_filters_and_dashboard_count_it_once(db_session: Session, app: FastAPI) -> None:
    """Listed under Unsubscribe and Handled only; counted once, not as waiting."""
    sequence = make_sent_sequence(db_session)
    _poll(db_session, sequence, _request(sequence))
    owner = _owner(db_session, sequence)
    client = _client(db_session, app, owner)

    def total(query: str) -> int:
        return client.get(f"/replies?{query}").json()["total"]

    assert (total("category=unsubscribe"), total("handled=true")) == (1, 1)
    assert (total("handled=false"), total("needs_attention=true")) == (0, 0)
    figures = dashboard.get_dashboard(db_session, owner)
    assert {i.category: i.count for i in figures.replies}[ReplyCategory.UNSUBSCRIBE] == 1
    assert figures.replies_awaiting_handling == 0
