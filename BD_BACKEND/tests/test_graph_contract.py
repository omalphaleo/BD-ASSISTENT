"""Contract tests: the Graph senders and sources give the same answers as the mock ones (M7-A9).

Needed because the rest of the app (send pipeline, poller, triage) only knows the `Sender` and
`MailSource` seams, so MAIL_PROVIDER=graph is safe only if the Graph side returns the same shapes
as the mock side for the same scenario. Every scenario runs twice (mode `mock` and `graph`) against
the real services on PostgreSQL; in graph mode Microsoft is the stateful `FakeMicrosoft` behind the
real GraphClient. Decision 4 of the A9 plan: only the shared interface outputs are compared.
Deliberate differences stay in their own tests and are not asserted equal here: the Graph-only
rules (approved mailbox, test-recipient list until M8, draft-first, 3 MB attachment limit), the
Message-ID Microsoft may assign, the delta cursor, and `is_simulated` (true only for mock replies).
"""

from dataclasses import replace
from datetime import timedelta

import pytest
from graph_fake_server import (  # noqa: F401 - fixtures are used by name
    FakeMicrosoft,
    microsoft_fixture,
    real_clock_afterwards_fixture,
    start_running_campaign,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.content.models import EmailStructureStep
from app.core import clock
from app.leads.models import PersonEmail
from app.mail import graph_sender, senders
from app.mail.contracts import EmailAttachment, SendResult
from app.mail.inbound import IngestKind, ingest_candidate
from app.mail.mock_source import MockMailSource
from app.mail.models import InboundMessage, MailThread, OutboxMessage
from app.mail.poller import poll_mailbox
from app.mail.reply_contracts import InboundCandidate
from app.mail.simulate import build_simulated_candidate
from app.mail.source import get_mail_source
from app.outreach.models import Mailbox, OutreachMessage, OutreachMessageStatus

FIRST, SECOND = EmailStructureStep.FIRST_EMAIL, EmailStructureStep.FOLLOW_UP_1
REPLY_TEXT = "Sounds interesting, please tell me more."


@pytest.fixture(params=["mock", "graph"])
def mode(request: pytest.FixtureRequest) -> str:
    """Run the test once with the mock providers and once with Graph on the fake Microsoft."""
    if request.param == "graph":
        request.getfixturevalue("microsoft")
    return request.param


def deliver(db: Session, mode: str, row: OutreachMessage) -> SendResult:
    """Send one queue row the way the pipeline does: graph mode stores a draft first."""
    if mode == "graph":
        senders.prepare_graph_draft(db, row)
    return senders.deliver_message(db, row)


def mark_sent(row: OutreachMessage) -> None:
    """What the send pipeline does after a successful send (the follow-up needs it)."""
    row.status = OutreachMessageStatus.SENT
    row.sent_at = clock.now()


def thread_of(db: Session, row: OutreachMessage) -> MailThread:
    """The conversation thread the send created for the row."""
    assert row.thread_id is not None
    thread = db.get(MailThread, row.thread_id)
    assert thread is not None
    return thread


def recipient_of(db: Session, row: OutreachMessage) -> str:
    """The prospect's address the row was sent to, lower-case."""
    address = db.get(PersonEmail, row.person_email_id)
    assert address is not None
    return address.address.lower()


def attachment() -> EmailAttachment:
    """A tiny synthetic file."""
    return EmailAttachment(
        filename="brochure.pdf", content_type="application/pdf", content=b"x", sha256="1" * 64
    )


# --- senders --------------------------------------------------------------------------------------


def test_first_email_result_has_the_same_shape(db_session: Session, mode: str) -> None:
    """Step 1: our Message-ID, a UTC send time, a conversation id, recorded once on the thread."""
    rows, mailbox = start_running_campaign(db_session)
    first = rows[FIRST]

    result = deliver(db_session, mode, first)

    assert result.message_id == senders.message_id_for(first.id, mailbox.address)
    assert result.sent_at.tzinfo is not None
    assert result.conversation_id
    assert thread_of(db_session, first).internet_message_ids == [result.message_id]


def test_a_follow_up_stays_in_the_thread(
    db_session: Session, mode: str, request: pytest.FixtureRequest
) -> None:
    """Step 2: a new Message-ID appended to the same thread, replying to step 1's Message-ID."""
    rows, mailbox = start_running_campaign(db_session)
    first, second = rows[FIRST], rows[SECOND]
    result_one = deliver(db_session, mode, first)
    mark_sent(first)

    result_two = deliver(db_session, mode, second)

    assert result_two.message_id not in (result_one.message_id, "")
    thread = thread_of(db_session, second)
    assert thread.id == thread_of(db_session, first).id
    assert thread.internet_message_ids == [result_one.message_id, result_two.message_id]
    # What each side recorded as the email's In-Reply-To header must be step 1's Message-ID.
    if mode == "mock":
        copy = db_session.scalars(
            select(OutboxMessage).where(OutboxMessage.outreach_message_id == second.id)
        ).one()
        assert copy.headers["In-Reply-To"] == result_one.message_id
    else:
        fake: FakeMicrosoft = request.getfixturevalue("microsoft")
        sent = [m for m in fake.messages_in("sentitems") if m["subject"].startswith("Re:")]
        headers = {h["name"]: h["value"] for h in sent[0]["internetMessageHeaders"]}
        assert headers["In-Reply-To"] == result_one.message_id


def test_the_sender_methods_reject_the_wrong_kind_of_email(db_session: Session, mode: str) -> None:
    """A first email cannot go through reply_in_thread and a reply cannot go through send."""
    rows, _ = start_running_campaign(db_session)
    first = rows[FIRST]
    email = senders.prepare_email(db_session, first)
    sender = senders.get_sender(db_session, first)

    with pytest.raises(ValueError):
        sender.reply_in_thread(email)
    with pytest.raises(ValueError):
        sender.send(replace(email, in_reply_to="<earlier@example.com>"))


def test_an_attachment_is_carried_to_the_sent_email(
    db_session: Session, mode: str, request: pytest.FixtureRequest
) -> None:
    """A small file reaches the stored copy (mock) or the Microsoft draft (graph) by name."""
    rows, _ = start_running_campaign(db_session)
    first = rows[FIRST]
    email = replace(senders.prepare_email(db_session, first), attachments=(attachment(),))
    if mode == "graph":
        client = senders.client_for_mailbox(first.mailbox_id)
        graph_sender.create_draft_for(db_session, first, email, client)

    senders.get_sender(db_session, first).send(email)

    if mode == "mock":
        copy = db_session.scalars(
            select(OutboxMessage).where(OutboxMessage.outreach_message_id == first.id)
        ).one()
        assert [item["filename"] for item in copy.attachments] == ["brochure.pdf"]
    else:
        fake: FakeMicrosoft = request.getfixturevalue("microsoft")
        assert fake.messages_in("sentitems")[0]["_attachments"] == ["brochure.pdf"]


# --- sources --------------------------------------------------------------------------------------


def sent_sequence(db: Session, mode: str) -> tuple[OutreachMessage, Mailbox, SendResult]:
    """Send step 1 in the given mode and mark it sent, so a reply has a thread to land on."""
    rows, mailbox = start_running_campaign(db)
    result = deliver(db, mode, rows[FIRST])
    mark_sent(rows[FIRST])
    db.flush()
    return rows[FIRST], mailbox, result


def receive_reply(
    db: Session,
    mode: str,
    first: OutreachMessage,
    mailbox: Mailbox,
    fake: FakeMicrosoft | None,
) -> None:
    """The prospect answers step 1: injected as a simulation (mock) or polled from Graph (graph)."""
    if mode == "mock":
        copy = db.scalars(
            select(OutboxMessage).where(OutboxMessage.outreach_message_id == first.id)
        ).one()
        candidate = build_simulated_candidate(db, copy.id, REPLY_TEXT)
        assert ingest_candidate(db, candidate).kind is IngestKind.STORED
        return
    assert fake is not None
    sent = fake.messages_in("sentitems")[0]
    fake.deliver_reply(sent, from_address=recipient_of(db, first), body=REPLY_TEXT)
    assert poll_mailbox(db, mailbox, get_mail_source(db, mailbox)).stored == 1


def stored_replies(db: Session) -> list[InboundMessage]:
    """Every stored inbound message."""
    return list(db.scalars(select(InboundMessage)))


def test_a_reply_is_stored_with_the_same_fields(
    db_session: Session, mode: str, request: pytest.FixtureRequest
) -> None:
    """Mock injection and Graph polling store the same row: thread, sender, subject, text."""
    first, mailbox, result = sent_sequence(db_session, mode)
    fake = request.getfixturevalue("microsoft") if mode == "graph" else None

    receive_reply(db_session, mode, first, mailbox, fake)

    (reply,) = stored_replies(db_session)
    assert reply.thread_id == first.thread_id
    assert reply.mailbox_id == mailbox.id
    assert reply.from_address == recipient_of(db_session, first)
    assert reply.subject.startswith("Re:")
    assert reply.body_text.strip() == REPLY_TEXT
    assert reply.in_reply_to == result.message_id
    assert reply.received_at.tzinfo is not None
    assert reply.is_simulated is (mode == "mock")  # the one deliberate difference


def test_polling_again_changes_nothing(
    db_session: Session, mode: str, request: pytest.FixtureRequest
) -> None:
    """After a reply was stored, the next poll finds nothing new and stores nothing more."""
    first, mailbox, _ = sent_sequence(db_session, mode)
    fake = request.getfixturevalue("microsoft") if mode == "graph" else None
    receive_reply(db_session, mode, first, mailbox, fake)

    again = poll_mailbox(db_session, mailbox, get_mail_source(db_session, mailbox))

    assert (again.stored, again.unmatched) == (0, 0)
    assert len(stored_replies(db_session)) == 1


def test_unrelated_mail_is_dropped_unstored(
    db_session: Session, mode: str, request: pytest.FixtureRequest
) -> None:
    """Mail answering none of our threads is not stored, whichever source it came from (D-016)."""
    first, mailbox, _ = sent_sequence(db_session, mode)
    if mode == "mock":
        stray = InboundCandidate(
            mailbox_id=mailbox.id,
            internet_message_id="<stray-1@news.example>",
            from_address="news@news.example",
            subject="Weekly newsletter",
            body_text="Unrelated.",
            received_at=clock.now() + timedelta(minutes=1),
        )
        assert ingest_candidate(db_session, stray).kind is IngestKind.UNMATCHED
    else:
        fake: FakeMicrosoft = request.getfixturevalue("microsoft")
        fake.deliver_mail(from_address="news@news.example", subject="Weekly", body="Unrelated.")
        result = poll_mailbox(db_session, mailbox, get_mail_source(db_session, mailbox))
        assert (result.stored, result.unmatched) == (0, 1)

    assert db_session.scalar(select(func.count()).select_from(InboundMessage)) == 0


def test_an_empty_inbox_gives_no_candidates(db_session: Session, mode: str) -> None:
    """A mailbox with no mail yields an empty poll from both sources."""
    _, mailbox, _ = sent_sequence(db_session, mode)
    source = get_mail_source(db_session, mailbox)

    assert (isinstance(source, MockMailSource)) is (mode == "mock")
    assert source.poll(mailbox) == []
