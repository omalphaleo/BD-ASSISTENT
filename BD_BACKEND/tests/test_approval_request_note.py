"""Tests for the optional note on a per-lead approval request (T-247).

Needed because a rep can now explain a special-approval request: POST
/campaigns/sequences/{id}/request-approval takes an optional body `note` (trimmed, at most 500
characters, blank stored as none). Checked here: with and without a note, the length limit, the
note shown in the review detail as `approval_request_note`, clearing on approve, send back and
cancel, and that the audit event never contains the note. A scripted fake engine stands in for
the drafting engine; all data is synthetic.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import (
    FakeDraftingEngine,
    RecordingSequenceQueue,
    make_campaign,
    make_reviewable_sequence,
)
from factories.core import make_user
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.campaigns.models import CampaignStatus, EmailSequence
from app.campaigns.review_api import get_regenerate_queue, get_review_engine
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app

REQUEST_URL = "/campaigns/sequences/{id}/request-approval"
SEQUENCES_URL = "/sequences"
NOTE = "Prospect asked for a custom price"


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's session, a fake engine and a recording queue."""
    engine, queue = FakeDraftingEngine(), RecordingSequenceQueue()

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    real_app.dependency_overrides[get_review_engine] = lambda: engine
    real_app.dependency_overrides[get_regenerate_queue] = lambda: queue
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User) -> TestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(session, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _ready(session: Session) -> tuple[User, User, EmailSequence]:
    """A rep, an admin and one Ready lead in the rep's campaign."""
    rep, admin = make_user(session), make_user(session, role=UserRole.ADMIN)
    campaign = make_campaign(session, owner=rep, status=CampaignStatus.AWAITING_REVIEW)
    return rep, admin, make_reviewable_sequence(session, campaign=campaign)


def _stored_note(session: Session, sequence: EmailSequence) -> str | None:
    """The note column re-read from the database."""
    session.expire_all()
    return session.get(EmailSequence, sequence.id).approval_request_note


def test_request_with_a_note_stores_it_trimmed_and_shows_it_in_the_detail(
    db_session: Session, app: FastAPI
) -> None:
    """A padded note is stored trimmed and returned as approval_request_note to rep and admin."""
    rep, admin, sequence = _ready(db_session)

    answer = _client(db_session, app, rep).post(
        REQUEST_URL.format(id=sequence.id), json={"note": f"  {NOTE}  "}
    )

    assert answer.status_code == 200
    assert answer.json()["summary"]["approval_request_note"] == NOTE
    assert _stored_note(db_session, sequence) == NOTE
    admin_view = _client(db_session, app, admin).get(f"{SEQUENCES_URL}/{sequence.id}")
    assert admin_view.json()["summary"]["approval_request_note"] == NOTE


@pytest.mark.parametrize("body", [None, {}, {"note": None}, {"note": ""}, {"note": "   "}])
def test_request_without_a_note_stores_none(
    db_session: Session, app: FastAPI, body: dict | None
) -> None:
    """No body, an empty body, null, an empty string and blanks all store no note."""
    rep, _, sequence = _ready(db_session)

    answer = _client(db_session, app, rep).post(REQUEST_URL.format(id=sequence.id), json=body)

    assert answer.status_code == 200
    assert answer.json()["summary"]["approval_request_note"] is None
    assert _stored_note(db_session, sequence) is None


def test_note_length_limit_is_500_characters(db_session: Session, app: FastAPI) -> None:
    """501 characters are refused with 422 and change nothing; exactly 500 are accepted."""
    rep, _, sequence = _ready(db_session)
    client = _client(db_session, app, rep)

    too_long = client.post(REQUEST_URL.format(id=sequence.id), json={"note": "x" * 501})
    assert too_long.status_code == 422
    assert _stored_note(db_session, sequence) is None

    accepted = client.post(REQUEST_URL.format(id=sequence.id), json={"note": "x" * 500})
    assert accepted.status_code == 200
    assert _stored_note(db_session, sequence) == "x" * 500


def test_audit_event_does_not_contain_the_note(db_session: Session, app: FastAPI) -> None:
    """The request writes its usual audit event and the note text appears nowhere in it."""
    rep, _, sequence = _ready(db_session)

    _client(db_session, app, rep).post(REQUEST_URL.format(id=sequence.id), json={"note": NOTE})

    events = list(
        db_session.scalars(select(AuditLog).where(AuditLog.action == "sequence.approval_requested"))
    )
    assert len(events) == 1
    assert NOTE not in str(events[0].__dict__)


def test_approve_clears_the_note(db_session: Session, app: FastAPI) -> None:
    """After the admin approves the request, the note is gone."""
    rep, admin, sequence = _ready(db_session)
    _client(db_session, app, rep).post(REQUEST_URL.format(id=sequence.id), json={"note": NOTE})

    answer = _client(db_session, app, admin).post(f"{SEQUENCES_URL}/{sequence.id}/approve")

    assert answer.status_code == 200
    assert _stored_note(db_session, sequence) is None


def test_send_back_clears_the_note(db_session: Session, app: FastAPI) -> None:
    """After the admin sends the lead back (rejects the request), the note is gone."""
    rep, admin, sequence = _ready(db_session)
    _client(db_session, app, rep).post(REQUEST_URL.format(id=sequence.id), json={"note": NOTE})

    answer = _client(db_session, app, admin).post(
        f"{SEQUENCES_URL}/{sequence.id}/send-back", json={"feedback": "Shorten it"}
    )

    assert answer.status_code == 200
    assert _stored_note(db_session, sequence) is None


def test_cancel_while_waiting_is_refused_keeps_note(db_session: Session, app: FastAPI) -> None:
    """A lead waiting for approval is locked for the rep: cancel answers 409 and the note stays."""
    rep, _, sequence = _ready(db_session)
    client = _client(db_session, app, rep)
    client.post(REQUEST_URL.format(id=sequence.id), json={"note": NOTE})

    answer = client.post(f"{SEQUENCES_URL}/{sequence.id}/reject")

    assert answer.status_code == 409
    assert _stored_note(db_session, sequence) == NOTE
