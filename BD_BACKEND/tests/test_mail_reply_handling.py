"""Tests of "Mark handled" with "Handle by AI" or "Handle manually" (T-675), on real PostgreSQL.

Needed because this choice can change what a reply means, stop emails and opt a person out, so it
must run each action once, never undo an opt-out, save everything or nothing, and keep the AI's
original result. Requests go through the real routes with a signed-in session; the alert queue is
a recording fake and nothing leaves the machine. Data is synthetic.
"""

import uuid
from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.compliance import make_opt_out
from factories.mail import (
    SentSequence,
    make_bounce_record,
    make_inbound_message,
    make_reply_classification,
    make_sent_sequence,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.classify_schema import MODEL_LABELS, ClassifierOutput, ReplyLabel, build_response_schema
from app.audit.models import AuditLog
from app.compliance.models import OptOut
from app.config import get_settings
from app.core import services
from app.core.models import User
from app.db import get_session
from app.leads.models import LeadEvent, Touch
from app.mail import replies
from app.mail.models import (
    ClassificationMethod,
    HandledVia,
    InboundMessage,
    ReplyCategory,
    ReplyClassification,
)
from app.mail.replies_api import get_notify_queue
from app.mail.timeline_schemas import TimelineGroup
from app.mail.timeline_sources import reply_events
from app.main import app as real_app
from app.notifications import dashboard, reply_alerts
from app.outreach.models import OutreachMessageStatus

SENDER = "prospect@example.com"


@pytest.fixture
def alerts() -> list[uuid.UUID]:
    """The reply ids the fake alert queue was asked to queue."""
    return []


@pytest.fixture
def app(db_session: Session, alerts: list[uuid.UUID]) -> Iterator[FastAPI]:
    """The real app on the test's session, with a recording stand-in for the job queue."""

    def session_override() -> Iterator[Session]:
        yield db_session

    def fake_queue() -> object:
        def queue(reply_id: uuid.UUID) -> bool:
            alerts.append(reply_id)
            return True

        return queue

    real_app.dependency_overrides[get_session] = session_override
    real_app.dependency_overrides[get_notify_queue] = fake_queue
    yield real_app
    real_app.dependency_overrides.clear()


def _owner(db: Session, sequence: SentSequence) -> User:
    """The campaign's owning rep."""
    owner = db.get(User, sequence.campaign.owner_id)
    assert owner is not None
    return owner


def _client(db: Session, app: FastAPI, user: User) -> TestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(db, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _setup(
    db: Session,
    app: FastAPI,
    category: ReplyCategory | None = ReplyCategory.INTERESTED,
    **fields: object,
) -> tuple[SentSequence, InboundMessage, TestClient]:
    """A sent sequence, one reply (unclassified row-less when category is None) and its owner.

    The classification is inserted directly, so no reply action has run yet: any change to the
    follow-ups or opt-outs in a test comes from the request under test.
    """
    sequence = make_sent_sequence(db)
    inbound = make_inbound_message(db, thread=sequence.thread, from_address=SENDER)
    if category is not None:
        make_reply_classification(db, inbound=inbound, category=category, **fields)
    return sequence, inbound, _client(db, app, _owner(db, sequence))


def _handle(client: TestClient, reply: InboundMessage, **body: object):
    """POST the handled route with the given choice."""
    return client.post(f"/replies/{reply.id}/handled", json=body)


def _stored(db: Session, reply: InboundMessage) -> ReplyClassification:
    """The reply's classification as the database has it now."""
    db.expire_all()
    return db.scalars(
        select(ReplyClassification).where(ReplyClassification.inbound_message_id == reply.id)
    ).one()


def _count(db: Session, model: type) -> int:
    """How many rows the table has."""
    return db.scalar(select(func.count()).select_from(model))


def _followups(sequence: SentSequence) -> set[OutreachMessageStatus]:
    """The statuses of the steps after the sent first one."""
    return {message.status for message in sequence.messages[1:]}


def _nothing_cancelled(sequence: SentSequence) -> bool:
    """True when no follow-up step was cancelled."""
    return OutreachMessageStatus.CANCELLED not in _followups(sequence)


def _audits(db: Session) -> list[AuditLog]:
    """The "reply.handled" audit rows."""
    return list(db.scalars(select(AuditLog).where(AuditLog.action == "reply.handled")))


def test_ai_result_is_shown_and_confirmed(
    db_session: Session, app: FastAPI, alerts: list[uuid.UUID]
) -> None:
    """Handle by AI keeps the result, records who and how, audits it and runs no action."""
    sequence, reply, client = _setup(db_session, app)
    owner = _owner(db_session, sequence)
    before = client.get(f"/replies/{reply.id}").json()
    assert (before["ai_result"], before["ai_unavailable_reason"]) == ("interested", None)

    answer = _handle(client, reply, via="ai")

    assert answer.status_code == 200
    body = answer.json()
    assert body["handled_via"] == "ai"
    assert body["handled_by_name"] == (owner.name or owner.email)
    assert body["handled_at"] is not None
    stored = _stored(db_session, reply)
    assert (stored.category, stored.ai_category) == (ReplyCategory.INTERESTED,) * 2
    assert stored.method is ClassificationMethod.AI
    assert _nothing_cancelled(sequence)
    assert alerts == []
    [audit] = _audits(db_session)
    assert audit.actor_user_id == owner.id and audit.occurred_at is not None
    assert audit.summary == {"via": "ai", "previous": "interested", "category": "interested"}


@pytest.mark.parametrize(
    ("category", "method", "reason"),
    [
        (None, None, "not classified"),
        (ReplyCategory.UNCLASSIFIED, ClassificationMethod.AI, "not given a result"),
        (ReplyCategory.UNCLEAR, ClassificationMethod.AI, "not sure"),
        (ReplyCategory.NOT_NOW, ClassificationMethod.MANUAL, "person"),
    ],
)
def test_ai_choice_is_refused_without_an_ai_result(
    db_session: Session,
    app: FastAPI,
    category: ReplyCategory | None,
    method: ClassificationMethod | None,
    reason: str,
) -> None:
    """No usable AI result: the reason is shown, the AI choice gets 409 and nothing is saved."""
    _, reply, client = _setup(db_session, app, category, **({"method": method} if method else {}))
    detail = client.get(f"/replies/{reply.id}").json()
    assert detail["ai_result"] is None and reason in detail["ai_unavailable_reason"]

    answer = _handle(client, reply, via="ai")

    assert answer.status_code == 409 and answer.json()["code"] == "no_ai_result"
    assert _audits(db_session) == []


@pytest.mark.parametrize(
    "body",
    [
        {"via": "manual"},
        {"via": "manual", "category": "unclear"},
        {"via": "manual", "category": "unclassified"},
        {"via": "manual", "category": "other"},
        {"via": "manual", "category": "other", "note": "   "},
        {"via": "manual", "category": "other", "note": "x" * 201},
        {"via": "manual", "category": "not_now", "note": "x" * 201},
        {"via": "ai", "note": "text"},
    ],
)
def test_forbidden_choices_are_unprocessable(
    db_session: Session, app: FastAPI, body: dict[str, str]
) -> None:
    """No result, an app-only result, missing "Other" text or a long note: 422, nothing saved."""
    _, reply, client = _setup(db_session, app)
    assert _handle(client, reply, **body).status_code == 422
    assert _stored(db_session, reply).handled_at is None


def test_manual_result_replaces_the_ai_result_everywhere(
    db_session: Session, app: FastAPI
) -> None:
    """Detail, list filter, dashboard and timeline show the new result; the original is kept."""
    sequence, reply, client = _setup(db_session, app)

    answer = _handle(
        client, reply, via="manual", category="not_interested", note="  <b>said no</b>  "
    )

    body = answer.json()
    assert (body["category"], body["handled_via"]) == ("not_interested", "manual")
    assert body["handled_note"] == "<b>said no</b>"  # stored as typed text, only trimmed
    assert _stored(db_session, reply).ai_category is ReplyCategory.INTERESTED
    assert client.get("/replies?category=not_interested").json()["total"] == 1
    assert client.get("/replies?category=interested").json()["total"] == 0
    figures = dashboard.get_dashboard(db_session, _owner(db_session, sequence))
    counts = {item.category: item.count for item in figures.replies}
    assert counts[ReplyCategory.NOT_INTERESTED] == 1
    assert counts[ReplyCategory.INTERESTED] == 0
    [event] = reply_events(db_session, sequence.campaign, TimelineGroup.REPLIES, 10)
    assert event.title == "Reply received: not interested"
    assert _followups(sequence) == {OutreachMessageStatus.CANCELLED}
    assert "note" not in _audits(db_session)[0].summary


def test_other_is_listed_and_runs_no_action(
    db_session: Session, app: FastAPI, alerts: list[uuid.UUID]
) -> None:
    """"Other" shows in lists and counts but cancels, opts out, records and alerts nothing."""
    sequence, reply, client = _setup(db_session, app)
    touches, events = _count(db_session, Touch), _count(db_session, LeadEvent)

    answer = _handle(client, reply, via="manual", category="other", note="Asked for a partner")

    assert answer.status_code == 200 and answer.json()["category"] == "other"
    assert client.get("/replies?category=other").json()["total"] == 1
    figures = dashboard.get_dashboard(db_session, _owner(db_session, sequence))
    assert {item.category: item.count for item in figures.replies}[ReplyCategory.OTHER] == 1
    assert _nothing_cancelled(sequence)
    assert (_count(db_session, Touch), _count(db_session, LeadEvent)) == (touches, events)
    assert _count(db_session, OptOut) == 0
    assert alerts == []
    assert reply_alerts.notify_new_reply(db_session, reply.id) == 0


def test_unsubscribe_opts_out_once_and_is_never_removed(
    db_session: Session, app: FastAPI
) -> None:
    """Manual unsubscribe adds one opt-out; with one already active no second one is added."""
    _, reply, client = _setup(db_session, app)
    make_opt_out(db_session, email_normalized=SENDER)
    assert client.get(f"/replies/{reply.id}").json()["lead_opted_out"] is True

    assert _handle(client, reply, via="manual", category="unsubscribe").status_code == 200

    assert _count(db_session, OptOut) == 1


def test_another_result_keeps_the_opt_out_and_restarts_nothing(
    db_session: Session, app: FastAPI
) -> None:
    """Unsubscribe changed to interested: the opt-out stays and no cancelled email returns."""
    sequence, reply, client = _setup(db_session, app, ReplyCategory.UNSUBSCRIBE)
    opt_out = make_opt_out(db_session, email_normalized=SENDER)
    for message in sequence.messages[1:]:
        message.status = OutreachMessageStatus.CANCELLED
    db_session.flush()

    answer = _handle(client, reply, via="manual", category="interested")

    assert answer.json()["lead_opted_out"] is True
    db_session.refresh(opt_out)
    assert opt_out.removed_at is None
    assert _followups(sequence) == {OutreachMessageStatus.CANCELLED}


def test_out_of_office_changed_marks_replied_cancels_and_alerts_once(
    db_session: Session, app: FastAPI, alerts: list[uuid.UUID]
) -> None:
    """Out of office corrected to interested has the actions of an interested reply."""
    sequence, reply, client = _setup(db_session, app, ReplyCategory.OUT_OF_OFFICE)
    assert sequence.person.replied_at is None

    assert _handle(client, reply, via="manual", category="interested").status_code == 200

    db_session.expire_all()
    assert sequence.person.replied_at == reply.received_at
    assert _followups(sequence) == {OutreachMessageStatus.CANCELLED}
    assert alerts == [reply.id]


def test_picking_the_ai_result_is_manual_but_repeats_nothing(
    db_session: Session, app: FastAPI, alerts: list[uuid.UUID]
) -> None:
    """Same result as the AI: recorded as manual, with no action, history entry or alert."""
    sequence, reply, client = _setup(db_session, app)
    touches, events = _count(db_session, Touch), _count(db_session, LeadEvent)

    answer = _handle(client, reply, via="manual", category="interested")

    assert answer.json()["handled_via"] == "manual"
    assert _nothing_cancelled(sequence)
    assert (_count(db_session, Touch), _count(db_session, LeadEvent)) == (touches, events)
    assert alerts == []


def test_a_failure_saves_nothing(
    db_session: Session, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The audit write fails: result, note, handled state and actions are all rolled back."""
    sequence, reply, client = _setup(db_session, app)
    db_session.commit()  # keep the setup when the request's work is rolled back

    def fail(*args: object, **kwargs: object) -> None:
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(replies, "record", fail)
    with pytest.raises(RuntimeError):
        _handle(client, reply, via="manual", category="unsubscribe", note="stop")
    db_session.rollback()

    stored = _stored(db_session, reply)
    assert (stored.category, stored.handled_at, stored.handled_note) == (
        ReplyCategory.INTERESTED,
        None,
        None,
    )
    assert _count(db_session, OptOut) == 0
    assert _nothing_cancelled(sequence)


@pytest.mark.parametrize("category", ["not_interested", "other"])
def test_a_reply_without_a_classification_can_be_handled_manually(
    db_session: Session, app: FastAPI, category: str
) -> None:
    """No classification row: the detail opens and manual handling creates the record."""
    _, reply, client = _setup(db_session, app, None)
    detail = client.get(f"/replies/{reply.id}").json()
    assert (detail["method"], detail["category"]) == ("none", "unclassified")

    answer = _handle(client, reply, via="manual", category=category, note="note")

    assert answer.status_code == 200
    stored = _stored(db_session, reply)
    assert stored.category.value == category
    assert (stored.ai_category, stored.handled_via) == (None, HandledVia.MANUAL)


def test_a_bounce_notice_still_cannot_be_opened_or_handled(
    db_session: Session, app: FastAPI
) -> None:
    """Opening unclassified replies must not expose bounce notices."""
    _, reply, client = _setup(db_session, app, None)
    make_bounce_record(db_session, inbound=reply)
    assert client.get(f"/replies/{reply.id}").status_code == 404
    assert _handle(client, reply, via="manual", category="other", note="x").status_code == 404


def test_the_second_person_sees_already_handled_and_overwrites_nothing(
    db_session: Session, app: FastAPI
) -> None:
    """A second handling or relabel gets 409 and the first choice stays."""
    sequence, reply, client = _setup(db_session, app, ReplyCategory.UNCLEAR)
    assert _handle(client, reply, via="manual", category="not_now").status_code == 200

    second = _handle(client, reply, via="manual", category="unsubscribe", note="late")

    assert second.status_code == 409 and second.json()["code"] == "already_handled"
    stored = _stored(db_session, reply)
    assert (stored.category, stored.handled_note) == (ReplyCategory.NOT_NOW, None)
    assert len(_audits(db_session)) == 1
    assert _count(db_session, OptOut) == 0


def test_a_handled_unclear_reply_cannot_be_relabeled(db_session: Session, app: FastAPI) -> None:
    """A reply handled before this change (still unclear) stays as it is."""
    _, reply, client = _setup(db_session, app, ReplyCategory.UNCLEAR)
    stored = _stored(db_session, reply)
    stored.handled_at = reply.received_at
    db_session.flush()

    answer = client.post(f"/replies/{reply.id}/label", json={"category": "interested"})

    assert answer.status_code == 409 and answer.json()["code"] == "already_handled"
    assert _stored(db_session, reply).category is ReplyCategory.UNCLEAR


def test_the_ai_can_never_return_other() -> None:
    """"other" is in neither the model's choices nor its schema, and an answer with it fails."""
    assert ReplyLabel.OTHER not in MODEL_LABELS
    assert "other" not in build_response_schema()["properties"]["category"]["enum"]
    with pytest.raises(ValueError, match="not one the model may choose"):
        ClassifierOutput(category="other", confidence=0.99)
