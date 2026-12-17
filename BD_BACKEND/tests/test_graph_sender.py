"""Tests of GraphSender, the get_sender switch and the graph-mode send pipeline (M7-A4).

Needed to prove the draft-then-send flow of docs/decisions/03 and the ten A4 decisions (T-498 to
T-508): the draft id is committed before anything is sent and survives a failure, a retry never
creates a second draft, the gates (approved mailbox, test recipients only until M8) fail closed
before any Graph call, permanent Graph errors fail fast with a safe reason, a 429 Retry-After only
ever postpones a retry, a follow-up replies to the stored parent, and mock mode is unchanged.
Microsoft is replaced by `FakeGraph`, which stands in for `GraphClient` (the HTTP layer has its own
tests in test_graph_client.py); the database is a real PostgreSQL and all data is synthetic.
"""

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from factories.core import make_setting
from factories.outreach import freeze_clock_at, make_startable_campaign, start_campaign_at
from procrastinate import testing
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.campaigns.models import EmailDraft
from app.content.models import EmailStructureStep
from app.core import clock
from app.leads.models import PersonEmail
from app.mail import graph_sender, senders
from app.mail.connection_contracts import (
    NOTIFY_MAILBOX_EVENT_TASK_NAME,
    GraphAuthError,
    GraphError,
    GraphPermanentError,
    GraphThrottledError,
    GraphTransientError,
)
from app.mail.contracts import EmailAttachment, RenderedEmail
from app.mail.graph_client import MAX_INLINE_ATTACHMENT_BYTES, GraphMessage
from app.mail.graph_sender import GraphSender
from app.mail.mock import MockSender
from app.mail.models import MailThread, OutboxMessage
from app.mail.rendering import message_id_for
from app.outreach import mailbox_gate, sending, tasks
from app.outreach.contracts import SendOutcome
from app.outreach.models import (
    Mailbox,
    MailboxConnectionStatus,
    OutreachMessage,
    OutreachMessageStatus,
    SendAttempt,
)
from app.outreach.retries import RETRY_DELAYS
from app.outreach.scheduler import scheduler_tick
from app.outreach.sending import SendRunResult, send_message
from app.outreach.settings import TEST_RECIPIENTS_KEY
from app.worker import app as worker_app

# Wednesday 9 December 2026, 10:00 in Kolkata: inside the sending window.
WEDNESDAY_10 = datetime(2026, 12, 9, 4, 30, tzinfo=UTC)
SENT_AT = datetime(2026, 12, 9, 4, 31, tzinfo=UTC)
FIRST, SECOND = EmailStructureStep.FIRST_EMAIL, EmailStructureStep.FOLLOW_UP_1
Status = OutreachMessageStatus
WORKER = "test-worker"


class FakeGraph:
    """Stands in for `GraphClient`: keeps drafts in memory and records every call by name.

    A test sets `fail[method]` to make that call raise, `rewrite_id` to make Microsoft report a
    different Message-ID after sending, `sent_items` for the Sent Items lookup, and
    `on_create_draft` to run code in the middle of draft creation.
    """

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.messages: dict[str, GraphMessage] = {}
        self.fail: dict[str, GraphError] = {}
        self.rewrite_id: str | None = None
        self.sent_items: tuple[GraphMessage, ...] = ()
        self.on_create_draft: Callable[[], None] | None = None
        self.fail_read_after_send = False
        self.reply_call: tuple[str, dict[str, object]] | None = None
        self.attached: list[str] = []
        self._sent = False
        self._count = 0

    def _enter(self, name: str) -> None:
        self.calls.append(name)
        if name in self.fail:
            raise self.fail[name]

    def _new_draft(self, internet_message_id: str) -> GraphMessage:
        self._count += 1
        draft = GraphMessage(
            id=f"draft-{self._count}",
            internet_message_id=internet_message_id,
            conversation_id="conversation-1",
            is_draft=True,
            received_at=None,
            sent_at=None,
        )
        self.messages[draft.id] = draft
        return draft

    def create_draft(self, **fields: str) -> GraphMessage:
        """A new-conversation draft."""
        self._enter("create_draft")
        draft = self._new_draft(fields["internet_message_id"])
        if self.on_create_draft is not None:
            self.on_create_draft()
        return draft

    def create_reply_draft(self, parent_message_id: str, **fields: object) -> GraphMessage:
        """A reply draft; remembers its parent and fields."""
        self._enter("create_reply_draft")
        self.reply_call = (parent_message_id, dict(fields))
        return self._new_draft(str(fields["internet_message_id"]))

    def add_attachment(self, draft_id: str, **fields: object) -> None:
        """Record the attached file name."""
        self._enter("add_attachment")
        self.attached.append(str(fields["filename"]))

    def send_draft(self, draft_id: str) -> None:
        """Turn the draft into a sent message, optionally under another Message-ID."""
        self._enter("send_draft")
        draft = self.messages[draft_id]
        self.messages[draft_id] = replace(
            draft,
            is_draft=False,
            sent_at=SENT_AT,
            internet_message_id=self.rewrite_id or draft.internet_message_id,
        )
        self._sent = True

    def get_message(self, message_id: str) -> GraphMessage | None:
        """The message, or None; can be made to fail once the send happened."""
        self._enter("get_message")
        if self._sent and self.fail_read_after_send:
            raise GraphTransientError("malformed_response")
        return self.messages.get(message_id)

    def list_sent_items(self, internet_message_id: str) -> tuple[GraphMessage, ...]:
        """The configured Sent Items answer."""
        self._enter("list_sent_items")
        return self.sent_items


@pytest.fixture(autouse=True)
def _real_clock() -> None:
    """Give every test the real clock back afterwards (freeze_clock_at shifts it)."""
    yield
    clock.reset_offset()


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> FakeGraph:
    """Graph mode on, with `FakeGraph` instead of the real client (nothing touches the network)."""
    fake = FakeGraph()
    monkeypatch.setattr(senders, "graph_enabled", lambda: True)
    monkeypatch.setattr(sending, "graph_enabled", lambda: True)
    monkeypatch.setattr(senders, "client_for_mailbox", lambda _mailbox_id: fake)
    return fake


def _setup(
    db: Session, *, approved: bool = True, allowed: bool = True
) -> tuple[dict[EmailStructureStep, OutreachMessage], Mailbox]:
    """A running one-lead campaign with step 1 scheduled; mailbox approved, recipient allowed."""
    freeze_clock_at(WEDNESDAY_10)
    campaign = make_startable_campaign(db)
    start_campaign_at(db, campaign, WEDNESDAY_10)
    scheduler_tick(db)
    rows = {
        db.get(EmailDraft, m.draft_id).step: m
        for m in db.scalars(
            select(OutreachMessage).where(OutreachMessage.campaign_id == campaign.id)
        )
    }
    mailbox = db.get(Mailbox, rows[FIRST].mailbox_id)
    if approved:
        mailbox.connection_status = MailboxConnectionStatus.APPROVED
    if allowed:
        address = db.get(PersonEmail, rows[FIRST].person_email_id).address
        make_setting(db, key=TEST_RECIPIENTS_KEY, value=[address.lower()], version=1)
    db.flush()
    return rows, mailbox


def _attempts(db: Session, message: OutreachMessage) -> list[SendAttempt]:
    """The send attempts of a row, oldest first."""
    return list(
        db.scalars(
            select(SendAttempt)
            .where(SendAttempt.message_id == message.id)
            .order_by(SendAttempt.attempt_number)
        )
    )


def _make_due(message: OutreachMessage) -> None:
    """Move a retry slot into the past so the next send_message call may claim the row."""
    message.scheduled_for = clock.now() - timedelta(minutes=1)
    message.next_retry_at = None


def test_step_one_is_drafted_committed_sent_and_recorded(
    db_session: Session, graph: FakeGraph
) -> None:
    """Step 1: draft then send; row sent with draft id and conversation id, no mock copy."""
    rows, mailbox = _setup(db_session)
    first = rows[FIRST]

    run = send_message(db_session, first.id, WORKER)

    assert (run.claimed, run.outcome) == (True, SendOutcome.SENT)
    assert graph.calls == ["create_draft", "get_message", "send_draft", "get_message"]
    assert first.status is Status.SENT
    assert (first.graph_draft_id, first.graph_message_id) == ("draft-1", "draft-1")
    assert first.sent_at == SENT_AT
    thread = db_session.scalars(select(MailThread)).one()
    assert thread.conversation_id == "conversation-1"
    assert thread.internet_message_ids == [message_id_for(first.id, mailbox.address)]
    assert db_session.scalars(select(OutboxMessage)).first() is None  # nothing went to the mock


def test_microsofts_own_message_id_wins_when_it_differs(
    db_session: Session, graph: FakeGraph
) -> None:
    """If Exchange reports another Message-ID after sending, that one goes into the thread."""
    rows, _ = _setup(db_session)
    graph.rewrite_id = "<rewritten-by-exchange@example.com>"

    send_message(db_session, rows[FIRST].id, WORKER)

    thread = db_session.scalars(select(MailThread)).one()
    assert thread.internet_message_ids == ["<rewritten-by-exchange@example.com>"]


def test_a_failed_read_back_never_fails_the_row(db_session: Session, graph: FakeGraph) -> None:
    """The read-back after send fails: the row is still sent, with our Message-ID and the clock."""
    rows, mailbox = _setup(db_session)
    graph.fail_read_after_send = True

    run = send_message(db_session, rows[FIRST].id, WORKER)

    assert run.outcome is SendOutcome.SENT
    thread = db_session.scalars(select(MailThread)).one()
    assert thread.internet_message_ids == [message_id_for(rows[FIRST].id, mailbox.address)]


def test_the_draft_id_survives_a_failed_send_and_a_retry_reuses_the_draft(
    db_session: Session, graph: FakeGraph
) -> None:
    """send_draft times out: draft id stays stored; the retry reuses that draft."""
    rows, _ = _setup(db_session)
    first = rows[FIRST]
    graph.fail["send_draft"] = GraphTransientError()

    run = send_message(db_session, first.id, WORKER)

    assert run.outcome is SendOutcome.RETRY_SCHEDULED
    assert first.graph_draft_id == "draft-1"  # committed before the send, not rolled back
    assert _attempts(db_session, first)[0].error_class == "GraphTransientError"

    del graph.fail["send_draft"]
    _make_due(first)
    again = send_message(db_session, first.id, WORKER)

    assert again.outcome is SendOutcome.SENT
    assert graph.calls.count("create_draft") == 1
    assert graph.calls.count("send_draft") == 2  # the failed attempt and the successful one


def test_a_draft_that_is_already_sent_is_reported_not_sent_again(
    db_session: Session, graph: FakeGraph
) -> None:
    """Microsoft accepted the send although we saw a timeout: the retry finds it sent, no resend."""
    rows, _ = _setup(db_session)
    first = rows[FIRST]
    graph.fail["send_draft"] = GraphTransientError()
    send_message(db_session, first.id, WORKER)
    graph.messages["draft-1"] = replace(graph.messages["draft-1"], is_draft=False, sent_at=SENT_AT)
    del graph.fail["send_draft"]
    _make_due(first)

    run = send_message(db_session, first.id, WORKER)

    assert run.outcome is SendOutcome.SENT
    assert graph.calls.count("send_draft") == 1  # only the first, failed attempt


def test_a_missing_draft_is_retried_and_never_re_created_here(
    db_session: Session, graph: FakeGraph
) -> None:
    """Microsoft has no such draft: retryable draft_not_found, still exactly one draft created."""
    rows, _ = _setup(db_session)
    first = rows[FIRST]
    graph.fail["send_draft"] = GraphTransientError()
    send_message(db_session, first.id, WORKER)
    graph.messages.clear()
    del graph.fail["send_draft"]
    _make_due(first)

    run = send_message(db_session, first.id, WORKER)

    assert run.outcome is SendOutcome.RETRY_SCHEDULED
    assert graph.calls.count("create_draft") == 1
    assert _attempts(db_session, first)[1].error_class == "GraphTransientError"


def test_an_unapproved_mailbox_is_deferred_before_any_graph_call(
    db_session: Session, graph: FakeGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pending mailbox: deferred with mailbox_not_approved (M7-B2, D8), Graph never called.

    Before M7-B2 this row failed at once and cancelled the sequence; the send-time recheck now
    defers it instead, so a re-approval lets the sequence go on. `graph_sender.check_may_send`
    stays as the second line of defence (next test).
    """
    rows, _ = _setup(db_session, approved=False)
    # Switched on after setup only: in graph mode Start itself refuses an unapproved mailbox (B1).
    monkeypatch.setattr(mailbox_gate, "graph_enabled", lambda: True)

    run = send_message(db_session, rows[FIRST].id, WORKER)

    assert run.outcome is SendOutcome.DEFERRED
    assert graph.calls == []
    assert rows[FIRST].status is Status.DEFERRED
    assert rows[FIRST].defer_reason == "mailbox_not_approved"
    assert _attempts(db_session, rows[FIRST]) == []
    assert rows[SECOND].status is Status.PLANNED  # the sequence is kept


def test_a_recipient_off_the_test_list_fails_fast_without_naming_the_address(
    db_session: Session, graph: FakeGraph
) -> None:
    """Not a test recipient: recipient_not_allowed, no Graph call, no address in what is stored."""
    rows, _ = _setup(db_session, allowed=False)
    address = db_session.get(PersonEmail, rows[FIRST].person_email_id).address

    run = send_message(db_session, rows[FIRST].id, WORKER)

    assert run.outcome is SendOutcome.FAILED
    assert graph.calls == []
    stored = _attempts(db_session, rows[FIRST])[0].error_class
    assert stored == "recipient_not_allowed"
    assert address not in stored


def test_a_revoked_mailbox_is_refused_even_when_a_draft_already_exists(
    db_session: Session, graph: FakeGraph
) -> None:
    """Revoked after the draft was stored: the sender's own gate refuses, the row is deferred.

    The send-time recheck is off here (this module leaves `mailbox_gate` in mock mode), so this
    is the second line of defence; since M7-B2 its refusal defers (D8) instead of failing.
    """
    rows, mailbox = _setup(db_session)
    graph.fail["send_draft"] = GraphTransientError()
    send_message(db_session, rows[FIRST].id, WORKER)
    mailbox.connection_status = MailboxConnectionStatus.REVOKED
    del graph.fail["send_draft"]
    _make_due(rows[FIRST])

    run = send_message(db_session, rows[FIRST].id, WORKER)

    assert run.outcome is SendOutcome.DEFERRED
    assert graph.calls.count("send_draft") == 1


def test_a_refused_mailbox_access_fails_fast_and_asks_for_the_owner_alert(
    db_session: Session, graph: FakeGraph
) -> None:
    """Consent revoked at Microsoft: fail fast with reconnect_needed and report the mailbox id."""
    rows, mailbox = _setup(db_session)
    graph.fail["create_draft"] = GraphAuthError()

    run = send_message(db_session, rows[FIRST].id, WORKER)

    assert run.outcome is SendOutcome.FAILED
    assert run.reconnect_mailbox_id == mailbox.id
    assert [a.error_class for a in _attempts(db_session, rows[FIRST])] == ["reconnect_needed"]


def test_another_permanent_graph_error_does_not_ask_for_an_alert(
    db_session: Session, graph: FakeGraph
) -> None:
    """A bad recipient fails fast with Graph's reason; only an access refusal raises the alert."""
    rows, _ = _setup(db_session)
    graph.fail["create_draft"] = GraphPermanentError("errorinvalidrecipients")

    run = send_message(db_session, rows[FIRST].id, WORKER)

    assert run.outcome is SendOutcome.FAILED
    assert run.reconnect_mailbox_id is None
    assert _attempts(db_session, rows[FIRST])[0].error_class == "errorinvalidrecipients"


def test_a_long_retry_after_postpones_the_retry_but_a_short_one_does_not_hurry_it(
    db_session: Session, graph: FakeGraph
) -> None:
    """429 with Retry-After 2 h: retry in 2 h; with 5 s: the normal 30 minutes (extend only)."""
    rows, _ = _setup(db_session)
    first = rows[FIRST]
    graph.fail["create_draft"] = GraphThrottledError(7200)

    run = send_message(db_session, first.id, WORKER)

    assert run.outcome is SendOutcome.RETRY_SCHEDULED
    assert abs(first.next_retry_at - (clock.now() + timedelta(hours=2))) < timedelta(minutes=1)
    assert first.scheduled_for == first.next_retry_at

    graph.fail["create_draft"] = GraphThrottledError(5)
    _make_due(first)
    send_message(db_session, first.id, WORKER)

    assert abs(first.next_retry_at - (clock.now() + RETRY_DELAYS[1])) < timedelta(minutes=1)


def test_a_worker_that_lost_its_claim_during_draft_creation_sends_nothing(
    db_session: Session, graph: FakeGraph
) -> None:
    """Recovery took the row over while the draft was created: no send, no result written."""
    rows, _ = _setup(db_session)
    first = rows[FIRST]

    def steal_the_claim() -> None:
        db_session.execute(
            update(OutreachMessage)
            .where(OutreachMessage.id == first.id)
            .values(claimed_by="another-worker")
        )

    graph.on_create_draft = steal_the_claim

    run = send_message(db_session, first.id, WORKER)

    assert (run.claimed, run.outcome) == (True, None)
    assert "send_draft" not in graph.calls
    assert first.status is Status.SENDING
    assert first.claimed_by == "another-worker"
    assert _attempts(db_session, first) == []


def _sent_step_one(db: Session, graph: FakeGraph) -> tuple[dict, Mailbox]:
    """Send step 1 through the pipeline so a thread and a stored Graph id exist for step 2."""
    rows, mailbox = _setup(db)
    send_message(db, rows[FIRST].id, WORKER)
    graph.calls.clear()
    return rows, mailbox


def test_a_follow_up_replies_to_the_stored_parent_and_names_the_recipient(
    db_session: Session, graph: FakeGraph
) -> None:
    """Step 2 becomes a reply draft on step 1's stored Graph id, addressed to the recipient."""
    rows, _ = _sent_step_one(db_session, graph)
    address = db_session.get(PersonEmail, rows[SECOND].person_email_id).address

    assert senders.prepare_graph_draft(db_session, rows[SECOND]) is True

    assert graph.calls == ["create_reply_draft"]
    parent, fields = graph.reply_call
    assert parent == rows[FIRST].graph_message_id
    assert fields["to_address"] == address
    assert rows[SECOND].graph_draft_id is not None


def test_a_follow_up_falls_back_to_sent_items_when_the_parent_id_is_missing(
    db_session: Session, graph: FakeGraph
) -> None:
    """No stored id on step 1: the parent is found in Sent Items by the Message-ID replied to."""
    rows, _ = _sent_step_one(db_session, graph)
    rows[FIRST].graph_message_id = None
    graph.sent_items = (replace(graph.messages["draft-1"], id="found-in-sent-items"),)

    senders.prepare_graph_draft(db_session, rows[SECOND])

    assert graph.calls == ["list_sent_items", "create_reply_draft"]
    assert graph.reply_call[0] == "found-in-sent-items"


def test_a_follow_up_without_a_findable_parent_fails_permanently(
    db_session: Session, graph: FakeGraph
) -> None:
    """Neither a stored id nor a Sent Items hit: permanent parent_message_not_found."""
    rows, _ = _sent_step_one(db_session, graph)
    rows[FIRST].graph_message_id = None

    with pytest.raises(GraphPermanentError) as caught:
        senders.prepare_graph_draft(db_session, rows[SECOND])

    assert caught.value.reason == "parent_message_not_found"
    assert not caught.value.retryable
    assert rows[SECOND].graph_draft_id is None


def test_an_oversized_file_is_refused_before_any_draft_exists(
    db_session: Session, graph: FakeGraph
) -> None:
    """A file over the inline limit raises attachment_too_large and creates no orphan draft."""
    rows, _ = _setup(db_session)
    email = senders.prepare_email(db_session, rows[FIRST])
    big = EmailAttachment(
        filename="big.pdf",
        content_type="application/pdf",
        content=b"0" * (MAX_INLINE_ATTACHMENT_BYTES + 1),
        sha256="0" * 64,
    )

    with pytest.raises(GraphPermanentError) as caught:
        graph_sender.create_draft_for(
            db_session, rows[FIRST], replace(email, attachments=(big,)), graph
        )

    assert caught.value.reason == "attachment_too_large"
    assert graph.calls == []


def test_attachments_are_added_before_the_draft_id_is_stored(
    db_session: Session, graph: FakeGraph
) -> None:
    """A small file is attached to the draft; the stored draft is therefore always complete."""
    rows, _ = _setup(db_session)
    email = senders.prepare_email(db_session, rows[FIRST])
    small = EmailAttachment(
        filename="brochure.pdf", content_type="application/pdf", content=b"x", sha256="1" * 64
    )

    graph_sender.create_draft_for(
        db_session, rows[FIRST], replace(email, attachments=(small,)), graph
    )

    assert graph.calls == ["create_draft", "add_attachment"]
    assert graph.attached == ["brochure.pdf"]
    assert rows[FIRST].graph_draft_id == "draft-1"


def test_mock_mode_is_unchanged(db_session: Session) -> None:
    """Without graph mode get_sender returns the MockSender and prepare_graph_draft does nothing."""
    rows, _ = _setup(db_session, approved=False, allowed=False)

    assert isinstance(senders.get_sender(db_session, rows[FIRST]), MockSender)
    assert senders.prepare_graph_draft(db_session, rows[FIRST]) is False
    assert rows[FIRST].graph_draft_id is None


def test_get_sender_in_graph_mode_returns_the_graph_sender_or_refuses(
    db_session: Session, graph: FakeGraph
) -> None:
    """Approved: a GraphSender; a pending mailbox is refused, never swapped for a mock."""
    rows, mailbox = _setup(db_session)
    assert isinstance(senders.get_sender(db_session, rows[FIRST]), GraphSender)

    mailbox.connection_status = MailboxConnectionStatus.PENDING_APPROVAL
    with pytest.raises(GraphPermanentError) as caught:
        senders.get_sender(db_session, rows[FIRST])
    assert caught.value.reason == "mailbox_not_approved"


def _email(in_reply_to: str | None) -> RenderedEmail:
    """A minimal rendered email with or without In-Reply-To."""
    return RenderedEmail(
        mailbox_id=uuid.uuid4(),
        to_address="a@example.com",
        subject="s",
        html_body="<p>b</p>",
        text_body="b",
        message_id="<m@example.com>",
        in_reply_to=in_reply_to,
        references=(),
        match_token="t",
        conversation_id="c",
    )


def test_the_sender_methods_reject_the_wrong_kind_of_email(
    db_session: Session, graph: FakeGraph
) -> None:
    """Like the mock: send() refuses a reply and reply_in_thread() refuses a first email."""
    rows, _ = _setup(db_session)
    sender = GraphSender(db_session, rows[FIRST], graph)

    with pytest.raises(ValueError, match="cannot carry"):
        sender.send(_email("<p@example.com>"))
    with pytest.raises(ValueError, match="must carry"):
        sender.reply_in_thread(_email(None))


def test_sending_without_a_stored_draft_is_refused(db_session: Session, graph: FakeGraph) -> None:
    """The pipeline must store a draft first; a sender called without one fails, never guesses."""
    rows, _ = _setup(db_session)

    with pytest.raises(GraphPermanentError) as caught:
        GraphSender(db_session, rows[FIRST], graph).send(_email(None))

    assert caught.value.reason == "draft_missing"


# --- the owner's "reconnect needed" alert, queued by task name -----------------------------------


def test_the_reconnect_alert_is_queued_once_by_name_with_ids_only() -> None:
    """Two failures for one mailbox queue one waiting job named in the contract, ids only."""
    connector = testing.InMemoryConnector()
    mailbox_id = uuid.uuid4()
    with worker_app.replace_connector(connector):
        asyncio.run(tasks.queue_reconnect_alert(mailbox_id))
        asyncio.run(tasks.queue_reconnect_alert(mailbox_id))

    jobs = list(connector.jobs.values())
    assert len(jobs) == 1
    assert jobs[0]["task_name"] == NOTIFY_MAILBOX_EVENT_TASK_NAME
    assert jobs[0]["args"] == {"mailbox_id": str(mailbox_id), "event": "needs_reconnect"}


def test_the_send_task_queues_the_alert_only_when_the_service_asks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The async send task queues the alert for a reported mailbox and nothing otherwise."""
    queued: list[uuid.UUID] = []

    async def record(mailbox_id: uuid.UUID) -> None:
        queued.append(mailbox_id)

    monkeypatch.setattr(tasks, "queue_reconnect_alert", record)
    mailbox_id = uuid.uuid4()
    monkeypatch.setattr(
        tasks, "_send_one", lambda _id: SendRunResult(claimed=True, reconnect_mailbox_id=mailbox_id)
    )
    asyncio.run(tasks.send_message_task("11111111-1111-1111-1111-111111111111"))
    monkeypatch.setattr(tasks, "_send_one", lambda _id: SendRunResult(claimed=True))
    asyncio.run(tasks.send_message_task("11111111-1111-1111-1111-111111111111"))

    assert queued == [mailbox_id]
