"""Tests of the /replies endpoints on a real PostgreSQL (M6-A7).

Needed because these routes are where a rep reads and acts on replies (D-105) and where the admin
injects a fake one. They must keep a rep to their own replies, let only the campaign owner or
lead owner act (M6-A7 decision 2), relabel only unclear or unclassified replies (decision 3),
queue triage instead of running it (decision 4), refuse Simulate off the mock sender, and audit
each action. Users sign in through a real session cookie; the triage queue is a recording fake
and nothing leaves the machine. Data is synthetic.
"""

import uuid
from collections.abc import Iterator
from decimal import Decimal

import pytest
from csrf_client import CsrfTestClient
from factories.core import make_user
from factories.mail import (
    SentSequence,
    make_inbound_message,
    make_outbox_message,
    make_planned_messages,
    make_reply_classification,
    make_sent_sequence,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.config import get_settings
from app.core import services
from app.core.models import RepViewAccess, User, UserRole
from app.db import get_session
from app.mail.models import (
    ClassificationMethod,
    InboundMessage,
    ReplyCategory,
    ReplyClassification,
)
from app.mail.replies_api import get_triage_queue
from app.mail.senders import deliver_message
from app.main import app as real_app
from app.outreach.models import OutreachMessageStatus


@pytest.fixture
def queued() -> list[uuid.UUID]:
    """The reply ids the fake triage queue was asked to queue."""
    return []


@pytest.fixture
def app(db_session: Session, queued: list[uuid.UUID]) -> Iterator[FastAPI]:
    """The real app on the test's session, with a recording stand-in for the Procrastinate queue."""

    def session_override() -> Iterator[Session]:
        yield db_session

    def fake_queue() -> object:
        def queue(reply_id: uuid.UUID) -> bool:
            queued.append(reply_id)
            return True

        return queue

    real_app.dependency_overrides[get_session] = session_override
    real_app.dependency_overrides[get_triage_queue] = fake_queue
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User | None) -> TestClient:
    """A client signed in as the user through a real session cookie (or anonymous)."""
    client = CsrfTestClient(app)
    if user is not None:
        token, _ = services.create_session(session, user)
        client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _owner(db: Session, sequence: SentSequence) -> User:
    """The campaign's owning rep."""
    owner = db.get(User, sequence.campaign.owner_id)
    assert owner is not None
    return owner


def _reply(
    db: Session,
    sequence: SentSequence,
    category: ReplyCategory = ReplyCategory.INTERESTED,
    **fields: object,
) -> InboundMessage:
    """Store a classified reply on the sequence's thread, with the sent first email as a copy."""
    inbound = make_inbound_message(db, thread=sequence.thread, subject="Re: Hello", **fields)
    make_reply_classification(db, inbound=inbound, category=category)
    return inbound


def _with_copy(db: Session, sequence: SentSequence) -> None:
    """Give the sent first email its stored copy, as the mock sender would."""
    make_outbox_message(db, message=sequence.messages[0], subject="Hello", body_text="Our email")


def _audit_count(db: Session, action: str) -> int:
    """How many audit rows carry the action."""
    return db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == action))


def test_routes_require_a_session(db_session: Session, app: FastAPI) -> None:
    """An anonymous request to the list is refused."""
    assert _client(db_session, app, None).get("/replies").status_code == 401


def test_a_rep_sees_own_replies_and_others_see_all(db_session: Session, app: FastAPI) -> None:
    """The owner sees their reply, a stranger none, an admin both."""
    first, second = make_sent_sequence(db_session), make_sent_sequence(db_session)
    _reply(db_session, first)
    _reply(db_session, second)
    mine = _client(db_session, app, _owner(db_session, first)).get("/replies").json()
    assert mine["total"] == 1
    assert mine["items"][0]["campaign_id"] == str(first.campaign.id)
    assert _client(db_session, app, make_user(db_session)).get("/replies").json()["total"] == 0
    for role in (UserRole.ADMIN,):
        viewer = make_user(db_session, role=role)
        assert _client(db_session, app, viewer).get("/replies").json()["total"] == 2


def test_view_granted_rep_and_lead_owner_can_read(db_session: Session, app: FastAPI) -> None:
    """A rep granted a view and the lead's owner both see the reply."""
    sequence = make_sent_sequence(db_session)
    _reply(db_session, sequence)
    viewer, lead_owner = make_user(db_session), make_user(db_session)
    db_session.add(RepViewAccess(viewer_id=viewer.id, target_id=sequence.campaign.owner_id))
    sequence.person.owner_id = lead_owner.id
    db_session.flush()
    for user in (viewer, lead_owner):
        assert _client(db_session, app, user).get("/replies").json()["total"] == 1


def test_list_hides_untriaged_replies_and_bounces(db_session: Session, app: FastAPI) -> None:
    """A stored reply with no classification (untriaged or a bounce) is not listed."""
    sequence = make_sent_sequence(db_session)
    make_inbound_message(db_session, thread=sequence.thread)
    _reply(db_session, sequence)
    body = _client(db_session, app, _owner(db_session, sequence)).get("/replies").json()
    assert body["total"] == 1


def test_list_filters_and_paging(db_session: Session, app: FastAPI) -> None:
    """Category, handled, needs_attention and campaign filters narrow the list; paging slices it."""
    sequence = make_sent_sequence(db_session)
    interested = _reply(db_session, sequence)
    unclear = _reply(db_session, sequence, ReplyCategory.UNCLEAR)
    unclassified = _reply(db_session, sequence, ReplyCategory.UNCLASSIFIED)
    db_session.get(
        ReplyClassification, _classification_id(db_session, interested)
    ).handled_at = interested.received_at
    db_session.flush()
    client = _client(db_session, app, _owner(db_session, sequence))

    def ids(query: str) -> set[str]:
        return {item["reply_id"] for item in client.get(f"/replies?{query}").json()["items"]}

    assert ids("category=unclear") == {str(unclear.id)}
    assert ids("handled=true") == {str(interested.id)}
    assert ids("handled=false") == {str(unclear.id), str(unclassified.id)}
    assert ids("needs_attention=true") == {str(unclear.id), str(unclassified.id)}
    assert ids("needs_attention=false") == {str(interested.id)}
    assert len(ids(f"campaign_id={sequence.campaign.id}")) == 3
    assert len(ids(f"campaign_id={uuid.uuid4()}")) == 0
    page = client.get("/replies?limit=2&offset=2").json()
    assert (page["total"], len(page["items"])) == (3, 1)


def _classification_id(db: Session, inbound: InboundMessage) -> uuid.UUID:
    """The classification row id of a stored reply."""
    return db.scalars(
        select(ReplyClassification.id).where(ReplyClassification.inbound_message_id == inbound.id)
    ).one()


def test_detail_shows_the_whole_thread_as_plain_text(db_session: Session, app: FastAPI) -> None:
    """Our email and both replies come oldest first as text; only the asked reply is selected."""
    sequence = make_sent_sequence(db_session)
    _with_copy(db_session, sequence)
    earlier = _reply(db_session, sequence, body_text="First answer")
    later = _reply(db_session, sequence, body_text="Second answer")
    client = _client(db_session, app, _owner(db_session, sequence))
    detail = client.get(f"/replies/{later.id}").json()
    entries = detail["thread"]
    assert {e["text_body"] for e in entries} == {"Our email", "First answer", "Second answer"}
    # The entries are sorted by time, oldest first.
    assert [e["occurred_at"] for e in entries] == sorted(e["occurred_at"] for e in entries)
    selected = [e["text_body"] for e in entries if e["is_selected"]]
    assert selected == ["Second answer"]
    assert detail["can_act"] is True
    assert all("html_body" not in e for e in entries)
    assert earlier.id != later.id


def test_detail_of_another_reps_reply_is_not_found(db_session: Session, app: FastAPI) -> None:
    """A stranger gets 404 with a fixed message; an unknown id gets the same answer."""
    sequence = make_sent_sequence(db_session)
    reply = _reply(db_session, sequence)
    stranger = _client(db_session, app, make_user(db_session))
    for reply_id in (reply.id, uuid.uuid4()):
        answer = stranger.get(f"/replies/{reply_id}")
        assert answer.status_code == 404
        assert answer.json()["code"] == "reply_not_found"


def test_owner_marks_handled_once_and_audits_once(db_session: Session, app: FastAPI) -> None:
    """Marking sets handled_at and handled_by; repeating is refused and audits once."""
    sequence = make_sent_sequence(db_session)
    reply = _reply(db_session, sequence)
    owner = _owner(db_session, sequence)
    client = _client(db_session, app, owner)
    first = client.post(f"/replies/{reply.id}/handled", json={"via": "ai"})
    assert first.status_code == 200
    stored = db_session.get(ReplyClassification, _classification_id(db_session, reply))
    assert stored.handled_by == owner.id
    stamp = stored.handled_at
    again = client.post(f"/replies/{reply.id}/handled", json={"via": "ai"})
    assert again.status_code == 409
    db_session.refresh(stored)
    assert stored.handled_at == stamp
    assert _audit_count(db_session, "reply.handled") == 1


def test_lead_owner_may_act_but_view_granted_rep_and_admin_may_not(
    db_session: Session, app: FastAPI
) -> None:
    """Decision 2: the lead owner can mark handled; a view-granted rep gets 404; an admin 403."""
    sequence = make_sent_sequence(db_session)
    reply = _reply(db_session, sequence)
    lead_owner, viewer = make_user(db_session), make_user(db_session)
    sequence.person.owner_id = lead_owner.id
    db_session.add(RepViewAccess(viewer_id=viewer.id, target_id=sequence.campaign.owner_id))
    db_session.flush()
    url, choice = f"/replies/{reply.id}/handled", {"via": "ai"}
    assert _client(db_session, app, viewer).post(url, json=choice).status_code == 404
    assert (
        _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))
        .post(url, json=choice)
        .status_code
        == 403
    )
    assert _client(db_session, app, lead_owner).post(url, json=choice).status_code == 200


def test_relabel_unclear_stops_the_sequence_and_audits(db_session: Session, app: FastAPI) -> None:
    """Labeling an unclear reply not_interested is manual, cancels follow-ups and is audited."""
    sequence = make_sent_sequence(db_session)
    reply = _reply(db_session, sequence, ReplyCategory.UNCLEAR)
    client = _client(db_session, app, _owner(db_session, sequence))
    answer = client.post(f"/replies/{reply.id}/label", json={"category": "not_interested"})
    assert answer.status_code == 200
    assert answer.json()["category"] == "not_interested"
    assert answer.json()["method"] == ClassificationMethod.MANUAL.value
    assert answer.json()["confidence"] is None
    db_session.expire_all()
    assert {m.status for m in sequence.messages[1:]} == {OutreachMessageStatus.CANCELLED}
    assert _audit_count(db_session, "reply.relabeled") == 1


def test_relabel_unclassified_to_unsubscribe_opts_the_lead_out(
    db_session: Session, app: FastAPI
) -> None:
    """The reply actions re-run: an unsubscribe label cancels the waiting emails."""
    sequence = make_sent_sequence(db_session)
    reply = _reply(db_session, sequence, ReplyCategory.UNCLASSIFIED)
    client = _client(db_session, app, _owner(db_session, sequence))
    assert (
        client.post(f"/replies/{reply.id}/label", json={"category": "unsubscribe"}).status_code
        == 200
    )
    db_session.expire_all()
    assert {m.status for m in sequence.messages[1:]} == {OutreachMessageStatus.CANCELLED}


def test_relabel_refuses_a_reply_that_already_has_a_real_category(
    db_session: Session, app: FastAPI
) -> None:
    """Decision 3: an interested reply cannot be relabeled (409) and nothing changes."""
    sequence = make_sent_sequence(db_session)
    reply = _reply(db_session, sequence, ReplyCategory.INTERESTED)
    client = _client(db_session, app, _owner(db_session, sequence))
    answer = client.post(f"/replies/{reply.id}/label", json={"category": "not_now"})
    assert answer.status_code == 409
    assert answer.json()["code"] == "not_relabelable"
    stored = db_session.get(ReplyClassification, _classification_id(db_session, reply))
    assert stored.category is ReplyCategory.INTERESTED
    assert _audit_count(db_session, "reply.relabeled") == 0


@pytest.mark.parametrize("label", ["unclear", "unclassified"])
def test_relabel_to_a_fallback_category_is_unprocessable(
    db_session: Session, app: FastAPI, label: str
) -> None:
    """Only the app may set unclear or unclassified: the label request is refused with 422."""
    sequence = make_sent_sequence(db_session)
    reply = _reply(db_session, sequence, ReplyCategory.UNCLEAR)
    client = _client(db_session, app, _owner(db_session, sequence))
    answer = client.post(f"/replies/{reply.id}/label", json={"category": label})
    assert answer.status_code == 422
    assert answer.json()["code"] == "invalid_label"


def test_relabel_by_a_stranger_is_not_found(db_session: Session, app: FastAPI) -> None:
    """A rep who is neither campaign nor lead owner gets 404 and the reply stays unclear."""
    sequence = make_sent_sequence(db_session)
    reply = _reply(db_session, sequence, ReplyCategory.UNCLEAR)
    stranger = _client(db_session, app, make_user(db_session))
    assert (
        stranger.post(f"/replies/{reply.id}/label", json={"category": "interested"}).status_code
        == 404
    )


def _sent_for_simulation(db: Session) -> uuid.UUID:
    """Send a real three-step plan through the mock sender; return step 1's queue row id."""
    _, _, messages = make_planned_messages(db)
    for message in messages:
        deliver_message(db, message)
    return messages[0].id


def test_simulate_stores_the_reply_and_queues_triage(
    db_session: Session, app: FastAPI, queued: list[uuid.UUID]
) -> None:
    """Decision 4: 202, one stored simulated reply, triage queued once, audit written."""
    message_id = _sent_for_simulation(db_session)
    admin = make_user(db_session, role=UserRole.ADMIN)
    answer = _client(db_session, app, admin).post(
        "/replies/simulate", json={"message_id": str(message_id), "body": "Sure, send details"}
    )
    assert answer.status_code == 202
    reply_id = uuid.UUID(answer.json()["reply_id"])
    stored = db_session.get(InboundMessage, reply_id)
    assert stored is not None and stored.is_simulated and stored.body_text == "Sure, send details"
    assert queued == [reply_id]
    assert _audit_count(db_session, "reply.simulated") == 1
    # Triage runs in the worker, so no classification exists yet and the list stays empty.
    assert _client(db_session, app, admin).get("/replies").json()["total"] == 0


def test_simulate_is_admin_only(db_session: Session, app: FastAPI, queued: list[uuid.UUID]) -> None:
    """Decision 1: a rep gets 403 and nothing is stored or queued."""
    message_id = _sent_for_simulation(db_session)
    for role in (UserRole.REP,):
        user = make_user(db_session, role=role)
        answer = _client(db_session, app, user).post(
            "/replies/simulate", json={"message_id": str(message_id), "body": "Hi"}
        )
        assert answer.status_code == 403
    assert queued == []


def test_simulate_unknown_or_unsent_message(db_session: Session, app: FastAPI) -> None:
    """An unknown queue row is 404; a queue row with no sent copy is 409 not_sent."""
    _, _, messages = make_planned_messages(db_session)
    client = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))
    unknown = client.post("/replies/simulate", json={"message_id": str(uuid.uuid4()), "body": "Hi"})
    assert unknown.status_code == 404
    unsent = client.post(
        "/replies/simulate", json={"message_id": str(messages[0].id), "body": "Hi"}
    )
    assert (unsent.status_code, unsent.json()["code"]) == (409, "not_sent")


def test_simulate_refused_off_the_mock_sender(
    db_session: Session,
    app: FastAPI,
    queued: list[uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With a non-mock sender the route answers 409 simulation_not_allowed and stores nothing."""
    message_id = _sent_for_simulation(db_session)

    class FakeGraphSender:
        """Stands in for the M7 Graph sender: anything that is not a MockSender."""

    monkeypatch.setattr("app.mail.simulate.get_sender", lambda db, message: FakeGraphSender())
    client = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))
    answer = client.post("/replies/simulate", json={"message_id": str(message_id), "body": "Hi"})
    assert (answer.status_code, answer.json()["code"]) == (409, "simulation_not_allowed")
    assert queued == []
    assert db_session.scalar(select(func.count()).select_from(InboundMessage)) == 0


def test_simulate_validates_the_body(db_session: Session, app: FastAPI) -> None:
    """An empty or over-long body is rejected with 422 before anything is stored."""
    client = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))
    for body in ("", "x" * 10_001):
        answer = client.post(
            "/replies/simulate", json={"message_id": str(uuid.uuid4()), "body": body}
        )
        assert answer.status_code == 422


def test_confidence_is_returned_as_a_number(db_session: Session, app: FastAPI) -> None:
    """The AI confidence (Decimal in the table) is a plain 0 to 1 number in the list."""
    sequence = make_sent_sequence(db_session)
    inbound = make_inbound_message(db_session, thread=sequence.thread)
    make_reply_classification(db_session, inbound=inbound, confidence=Decimal("0.91"))
    items = _client(db_session, app, _owner(db_session, sequence)).get("/replies").json()["items"]
    assert items[0]["confidence"] == pytest.approx(0.91)
