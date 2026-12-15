"""End-to-end backend tests of the M6 reply pipeline, from a reply to the rep's alert (M6-A8).

Needed because every stage of the pipeline is unit-tested on its own, but nothing proved that the
stages fit: simulate or poll, ingest, triage (rules before AI), reply actions, the queued notify
job, the alert, the follow-up clock and the email copy. These tests chain the real services and the
real task bodies on a real PostgreSQL. Only the edges are faked: the AI provider (`FakeProvider`),
the mail source (a list), the task queue (a recording stand-in) and the task sessions (the test
transaction). Reply text comes from tests/fixtures/replies/corpus.json. Data is synthetic.
"""

import asyncio
import contextlib
import dataclasses
import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from factories.core import make_user
from factories.mail import make_planned_messages
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.fake import FakeProvider
from app.ai.fake_classifier import failing_classifier, fake_classifier
from app.campaigns.models import CampaignStatus
from app.compliance.models import OptOut, OptOutSource
from app.core.clock import now
from app.core.models import User, UserRole
from app.leads.models import PersonEmail
from app.mail import replies, tasks
from app.mail.models import (
    BounceKind,
    BounceRecord,
    ClassificationMethod,
    InboundMessage,
    MailThread,
    OutboxMessage,
    ReplyCategory,
    ReplyClassification,
)
from app.mail.poller import find_untriaged_replies, poll_mailbox
from app.mail.reply_contracts import NOTIFY_REPLY_TASK_NAME, InboundCandidate
from app.mail.senders import deliver_message
from app.mail.simulate import SimulationNotAllowedError, build_simulated_candidate
from app.notifications import reply_tasks
from app.notifications.models import Notification, SlaReminder
from app.outreach.models import Mailbox, OutreachMessage, OutreachMessageStatus

CORPUS: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures" / "replies" / "corpus.json").read_text(encoding="utf-8")
)
AI_CATEGORIES: list[dict[str, str]] = CORPUS["ai_categories"]
UNSUBSCRIBE_RULE: list[dict[str, str]] = CORPUS["unsubscribe_rule"]
BOUNCES: dict[str, dict[str, str]] = {entry["kind"]: entry for entry in CORPUS["bounces"]}


class RecordingApp:
    """Stands in for the worker app: records the jobs queued by task name (no live queue)."""

    def __init__(self) -> None:
        self.names: list[str] = []
        self.locks: list[str] = []

    def configure_task(self, *, name: str, queueing_lock: str) -> "RecordingApp":
        self.names.append(name)
        self.locks.append(queueing_lock)
        return self

    async def defer_async(self, **kwargs: str) -> None:
        """Accept the job; nothing runs it, the test calls the task body itself."""


class ListSource:
    """Stands in for a MailSource: returns the same candidates on every poll."""

    def __init__(self, *candidates: InboundCandidate) -> None:
        self._candidates = list(candidates)

    def poll(self, mailbox: Mailbox) -> list[InboundCandidate]:
        """Return the same mail each time, like a source that re-reports an unread message."""
        return list(self._candidates)


@dataclasses.dataclass(frozen=True)
class Flow:
    """A rep's campaign whose first email was sent (through the mock sender), two steps waiting."""

    owner: User
    messages: list[OutreachMessage]  # step 1 (sent), follow-up 1 and 2 (planned)
    copy: OutboxMessage  # the mock Outbox copy of step 1
    address: str  # the address step 1 went to
    mailbox: Mailbox

    def later_steps(self, db: Session) -> list[OutreachMessageStatus]:
        """The current status of the two follow-ups."""
        for message in self.messages[1:]:
            db.refresh(message)
        return [message.status for message in self.messages[1:]]


def make_flow(db: Session) -> Flow:
    """Plan a real three-step sequence and send step 1 through the mock sender."""
    owner = make_user(db)
    campaign, mailbox, messages = make_planned_messages(db, owner=owner)
    deliver_message(db, messages[0])
    # The send pipeline marks the row sent; the factories stop short of it, so do it here.
    messages[0].status = OutreachMessageStatus.SENT
    messages[0].sent_at = messages[0].scheduled_for = now()
    campaign.status = CampaignStatus.RUNNING
    db.flush()
    copy = db.scalars(
        select(OutboxMessage).where(OutboxMessage.outreach_message_id == messages[0].id)
    ).one()
    address = db.get(PersonEmail, messages[0].person_email_id)
    assert address is not None
    return Flow(owner, messages, copy, address.normalized_address, mailbox)


class Pipeline:
    """Runs the real triage task body and, when it queues one, the real notify task body."""

    def __init__(self, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
        self._db = db
        self._monkeypatch = monkeypatch
        # Both task modules open their own session; give them the test transaction instead.
        for module in (tasks, reply_tasks):
            monkeypatch.setattr(
                module, "_session_factory", lambda: lambda: contextlib.nullcontext(db)
            )

    def run(self, reply_id: uuid.UUID, provider: FakeProvider | None) -> RecordingApp:
        """Triage one stored reply, then run the notify job if triage queued it."""
        recorder = RecordingApp()
        self._monkeypatch.setattr(tasks, "build_triage_provider", lambda settings: provider)
        self._monkeypatch.setattr(tasks, "app", recorder)
        asyncio.run(tasks.triage_inbound_task.func(inbound_message_id=str(reply_id)))
        if NOTIFY_REPLY_TASK_NAME in recorder.names:
            reply_tasks.notify_reply_task.func(str(reply_id))
        return recorder


@pytest.fixture
def pipeline(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> Pipeline:
    """The pipeline runner bound to the test transaction."""
    return Pipeline(db_session, monkeypatch)


@pytest.fixture
def admin(db_session: Session) -> User:
    """The admin who uses the Simulate reply endpoint (admin only, M6-A7)."""
    return make_user(db_session, role=UserRole.ADMIN)


def simulate_reply(
    db: Session, admin: User, flow: Flow, text: str, subject: str | None = None
) -> uuid.UUID:
    """Store a simulated reply to step 1 through the real service."""
    return replies.simulate(db, admin, flow.messages[0].id, text, subject)


def classification_of(db: Session, reply_id: uuid.UUID) -> ReplyClassification:
    """The one stored classification of a reply."""
    return db.scalars(
        select(ReplyClassification).where(ReplyClassification.inbound_message_id == reply_id)
    ).one()


def alerts_of(db: Session, reply_id: uuid.UUID) -> list[Notification]:
    """Every alert created for a reply."""
    return list(db.scalars(select(Notification).where(Notification.inbound_message_id == reply_id)))


def count(db: Session, model: type) -> int:
    """Row count of a model."""
    return db.scalar(select(func.count()).select_from(model)) or 0


def opt_out_for(db: Session, address: str) -> OptOut | None:
    """The opt-out of an address, if any."""
    return db.scalars(select(OptOut).where(OptOut.email_normalized == address.lower())).first()


# --- every category, from simulate to alert ---------------------------------------------------


@pytest.mark.parametrize("entry", AI_CATEGORIES, ids=lambda entry: entry["id"])
def test_each_category_flows_from_simulate_to_alert(
    db_session: Session, admin: User, pipeline: Pipeline, entry: dict[str, str]
) -> None:
    """Every category: stored, classified by the AI, acted on, alerted and emailed, per D-093."""
    flow = make_flow(db_session)
    reply_id = simulate_reply(db_session, admin, flow, entry["text"])
    category = ReplyCategory(entry["category"])

    recorder = pipeline.run(reply_id, fake_classifier(entry["category"], 0.95))

    classification = classification_of(db_session, reply_id)
    assert classification.category is category
    assert classification.method is ClassificationMethod.AI
    # Triage queues the notify job by name for every category, with the shared lock (no import).
    assert recorder.names == [NOTIFY_REPLY_TASK_NAME]
    assert recorder.locks == [tasks.notify_queueing_lock(reply_id)]
    alerts = alerts_of(db_session, reply_id)
    clocks = db_session.scalars(
        select(SlaReminder).where(SlaReminder.inbound_message_id == reply_id)
    ).all()
    if category is ReplyCategory.OUT_OF_OFFICE:
        # D-093: recorded only. The sequence continues and nobody is alerted or reminded.
        assert flow.later_steps(db_session) == [OutreachMessageStatus.PLANNED] * 2
        assert alerts == [] and clocks == []
        return
    assert flow.later_steps(db_session) == [OutreachMessageStatus.CANCELLED] * 2
    assert {alert.user_id for alert in alerts} >= {flow.owner.id}
    assert all(alert.emailed_at is not None for alert in alerts)  # the mock email copy ran
    assert len(clocks) == 1  # one follow-up clock per reply
    if category is ReplyCategory.UNSUBSCRIBE:
        optout = opt_out_for(db_session, flow.address)
        assert optout is not None and optout.source is OptOutSource.REPLY


def test_the_classifier_never_receives_contact_details(
    db_session: Session, admin: User, pipeline: Pipeline
) -> None:
    """A reply with a signature (phone and email) reaches the provider with neither (U19)."""
    entry = next(item for item in AI_CATEGORIES if item["id"] == "interested")
    flow = make_flow(db_session)
    reply_id = simulate_reply(db_session, admin, flow, entry["text"])
    provider = fake_classifier("interested")

    pipeline.run(reply_id, provider)

    assert len(provider.calls) == 1
    sent = provider.calls[0].user_content
    assert "sam.example@acme.example" not in sent
    assert "555 0132" not in sent


# --- rules run before the AI ------------------------------------------------------------------


@pytest.mark.parametrize("entry", UNSUBSCRIBE_RULE, ids=lambda entry: entry["id"])
def test_an_unsubscribe_reply_opts_out_without_any_ai_call(
    db_session: Session, admin: User, pipeline: Pipeline, entry: dict[str, str]
) -> None:
    """Each fixed unsubscribe wording: opt-out, sequence stopped, rep alerted, zero AI calls."""
    flow = make_flow(db_session)
    reply_id = simulate_reply(db_session, admin, flow, entry["text"], entry["subject"])
    provider = fake_classifier("interested")  # would say "interested" if it were ever asked

    pipeline.run(reply_id, provider)

    assert provider.calls == []
    classification = classification_of(db_session, reply_id)
    assert classification.category is ReplyCategory.UNSUBSCRIBE
    assert classification.method is ClassificationMethod.RULE
    assert opt_out_for(db_session, flow.address) is not None
    assert flow.later_steps(db_session) == [OutreachMessageStatus.CANCELLED] * 2
    assert alerts_of(db_session, reply_id)


def test_a_negated_unsubscribe_phrase_goes_to_the_ai(
    db_session: Session, admin: User, pipeline: Pipeline
) -> None:
    """ "Please don't unsubscribe me" is not a rule hit: no opt-out, the AI decides."""
    entry = CORPUS["not_an_unsubscribe"][0]
    flow = make_flow(db_session)
    reply_id = simulate_reply(db_session, admin, flow, entry["text"])
    provider = fake_classifier("interested")

    pipeline.run(reply_id, provider)

    assert len(provider.calls) == 1
    assert classification_of(db_session, reply_id).method is ClassificationMethod.AI
    assert opt_out_for(db_session, flow.address) is None


# --- polling: idempotent, unmatched mail never stored -----------------------------------------


def test_unsubscribe_reply_and_unrelated_mail_in_one_poll(
    db_session: Session, admin: User, pipeline: Pipeline
) -> None:
    """One poll: the unsubscribe creates an opt-out with no AI call, the stranger leaves no row."""
    flow = make_flow(db_session)
    unsubscribe = build_simulated_candidate(db_session, flow.copy.id, "Please remove me.")
    stranger = InboundCandidate(
        mailbox_id=flow.mailbox.id,
        internet_message_id="<noise-1@other.example>",
        from_address="stranger@other.example",
        subject="Newsletter",
        body_text="Buy our product now.",
        received_at=now(),
    )
    source = ListSource(unsubscribe, stranger)

    first = poll_mailbox(db_session, flow.mailbox, source)
    assert (first.stored, first.unmatched) == (1, 1)
    (reply_id,) = first.pending_triage
    provider = fake_classifier("interested")
    pipeline.run(reply_id, provider)

    assert provider.calls == []
    assert opt_out_for(db_session, flow.address) is not None
    assert count(db_session, InboundMessage) == 1  # only our own prospect's reply was stored
    stored_from = db_session.scalars(select(InboundMessage.from_address)).all()
    assert "stranger@other.example" not in stored_from


def test_polling_the_same_mail_twice_changes_nothing(
    db_session: Session, admin: User, pipeline: Pipeline
) -> None:
    """A second poll of the same mail is a no-op, and a retried job adds no alert or clock."""
    flow = make_flow(db_session)
    source = ListSource(build_simulated_candidate(db_session, flow.copy.id, "Tell me more"))

    first = poll_mailbox(db_session, flow.mailbox, source)
    (reply_id,) = first.pending_triage
    provider = fake_classifier("interested")
    pipeline.run(reply_id, provider)
    second = poll_mailbox(db_session, flow.mailbox, source)
    pipeline.run(reply_id, provider)  # the same triage and notify jobs run again

    assert (first.stored, first.duplicates) == (1, 0)
    assert (second.stored, second.duplicates) == (0, 1)
    assert second.pending_triage == ()  # already triaged, so the sweep has nothing to queue
    assert find_untriaged_replies(db_session, flow.mailbox.id) == []
    assert count(db_session, InboundMessage) == 1
    assert count(db_session, ReplyClassification) == 1
    assert len(provider.calls) == 1  # the retry read the stored result
    assert len(alerts_of(db_session, reply_id)) == 1
    assert count(db_session, SlaReminder) == 1


# --- AI down, low confidence, relabel ---------------------------------------------------------


@pytest.mark.parametrize(
    "provider_factory", [lambda: failing_classifier(permanent=True), lambda: None]
)
def test_ai_down_is_unclassified_and_still_stops_and_alerts(
    db_session: Session,
    admin: User,
    pipeline: Pipeline,
    provider_factory: Callable[[], FakeProvider | None],
) -> None:
    """A rejecting or missing AI gives `unclassified`: the sequence stops and the rep is told."""
    flow = make_flow(db_session)
    reply_id = simulate_reply(db_session, admin, flow, "Hmm, maybe.")

    pipeline.run(reply_id, provider_factory())

    assert classification_of(db_session, reply_id).category is ReplyCategory.UNCLASSIFIED
    assert flow.later_steps(db_session) == [OutreachMessageStatus.CANCELLED] * 2
    assert alerts_of(db_session, reply_id)


def test_low_confidence_is_unclear_then_the_rep_relabels_it(
    db_session: Session, admin: User, pipeline: Pipeline
) -> None:
    """Confidence 0.69 is unclear (stops, alerts); relabeling to unsubscribe opts out, once."""
    flow = make_flow(db_session)
    reply_id = simulate_reply(db_session, admin, flow, "Not sure what to say.")
    pipeline.run(reply_id, fake_classifier("interested", 0.69))
    assert classification_of(db_session, reply_id).category is ReplyCategory.UNCLEAR
    assert flow.later_steps(db_session) == [OutreachMessageStatus.CANCELLED] * 2
    assert opt_out_for(db_session, flow.address) is None

    detail = replies.relabel(db_session, flow.owner, reply_id, ReplyCategory.UNSUBSCRIBE)

    assert detail.category is ReplyCategory.UNSUBSCRIBE and detail.method == "manual"
    assert opt_out_for(db_session, flow.address) is not None
    with pytest.raises(replies.ReplyNotRelabelableError):  # a real label is final (A7 decision 3)
        replies.relabel(db_session, flow.owner, reply_id, ReplyCategory.INTERESTED)
    assert count(db_session, OptOut) == 1


# --- bounces ----------------------------------------------------------------------------------


def bounce_candidate(db: Session, flow: Flow, kind: str, copy: OutboxMessage) -> InboundCandidate:
    """A delivery-failure notice for `copy`, built from the corpus entry of this bounce kind."""
    entry = BOUNCES[kind]
    text = entry["text"].format(original_message_id=copy.internet_message_id, address=flow.address)
    return dataclasses.replace(
        build_simulated_candidate(db, copy.id, text),
        from_address=entry["from"],
        subject=entry["subject"],
    )


def poll_and_triage(
    db: Session, flow: Flow, pipeline: Pipeline, candidate: InboundCandidate
) -> tuple[uuid.UUID, FakeProvider, RecordingApp]:
    """Poll a one-mail source, then triage the stored notice with a provider that must stay idle."""
    result = poll_mailbox(db, flow.mailbox, ListSource(candidate))
    (reply_id,) = result.pending_triage
    provider = fake_classifier("interested")
    return reply_id, provider, pipeline.run(reply_id, provider)


def test_a_permanent_bounce_invalidates_the_address_and_stops_the_sequence(
    db_session: Session, pipeline: Pipeline
) -> None:
    """Permanent bounce: address invalid, follow-ups cancelled, no AI call, no alert (D-096)."""
    flow = make_flow(db_session)

    reply_id, provider, recorder = poll_and_triage(
        db_session, flow, pipeline, bounce_candidate(db_session, flow, "permanent", flow.copy)
    )

    bounce = db_session.scalars(select(BounceRecord)).one()
    assert bounce.kind is BounceKind.PERMANENT
    address = db_session.get(PersonEmail, flow.messages[0].person_email_id)
    assert address is not None and address.is_invalid is True
    assert flow.later_steps(db_session) == [OutreachMessageStatus.CANCELLED] * 2
    assert provider.calls == []
    assert recorder.names == [] and alerts_of(db_session, reply_id) == []
    assert count(db_session, ReplyClassification) == 0  # a bounce is not a reply (A5 decision 5)


def test_a_temporary_bounce_retries_once_then_counts_as_permanent(
    db_session: Session, pipeline: Pipeline
) -> None:
    """First temporary bounce re-queues the email; a second one invalidates the address."""
    flow = make_flow(db_session)
    first = bounce_candidate(db_session, flow, "temporary", flow.copy)
    poll_and_triage(db_session, flow, pipeline, first)

    step_one = flow.messages[0]
    db_session.refresh(step_one)
    address = db_session.get(PersonEmail, step_one.person_email_id)
    assert address is not None and address.is_invalid is False
    assert step_one.status is OutreachMessageStatus.PLANNED  # the same row, back in the queue
    assert step_one.idempotency_key.endswith(":retry1")
    assert flow.later_steps(db_session) == [OutreachMessageStatus.PLANNED] * 2

    # The retry is sent again (a new mock copy), and that email bounces temporarily too.
    deliver_message(db_session, step_one)
    step_one.status = OutreachMessageStatus.SENT
    step_one.sent_at = step_one.scheduled_for = now()
    db_session.flush()
    new_copy = db_session.scalars(
        select(OutboxMessage).where(OutboxMessage.outreach_message_id == step_one.id)
    ).one()
    poll_and_triage(
        db_session, flow, pipeline, bounce_candidate(db_session, flow, "temporary", new_copy)
    )

    kinds = db_session.scalars(select(BounceRecord.kind).order_by(BounceRecord.created_at)).all()
    assert kinds == [BounceKind.TEMPORARY, BounceKind.PERMANENT]
    db_session.refresh(address)
    assert address.is_invalid is True
    assert flow.later_steps(db_session) == [OutreachMessageStatus.CANCELLED] * 2


# --- simulate is mock-only --------------------------------------------------------------------


def test_simulate_is_refused_unless_the_mock_sender_is_active(
    db_session: Session, admin: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under a non-mock sender, Simulate raises and stores nothing (plan §12)."""
    flow = make_flow(db_session)

    class NotTheMockSender:
        """Stands in for the M7 Graph sender: anything that is not a MockSender."""

    monkeypatch.setattr("app.mail.simulate.get_sender", lambda db, message: NotTheMockSender())

    with pytest.raises(SimulationNotAllowedError):
        simulate_reply(db_session, admin, flow, "Hello")
    assert count(db_session, InboundMessage) == 0
    assert db_session.scalars(select(MailThread)).one() is not None  # the thread is untouched
