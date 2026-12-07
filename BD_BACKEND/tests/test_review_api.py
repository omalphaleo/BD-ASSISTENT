"""Tests for reading and editing sequences through /sequences on a real PostgreSQL (M4-B4).

Needed because the review is where the server protects the drafts: a rep sees only own sequences
(managers and admins read everything but change nothing), an edit carries AI sections only and
the final text is rebuilt by the engine, a crafted request that names a fixed section changes
nothing, and every edit re-runs the checks and keeps the earlier text on record. A scripted fake
engine stands in for W1's engine (never Gemini); users and leads are synthetic.
"""

import uuid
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
from app.campaigns.models import (
    DraftValidationStatus,
    EmailDraft,
    EmailSequence,
    SequenceStatus,
    ValidationResult,
)
from app.campaigns.review_api import get_regenerate_queue, get_review_engine
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app

SEQUENCES_URL = "/sequences"


@pytest.fixture
def engine() -> FakeDraftingEngine:
    """The scripted stand-in for the drafting engine, shared by the app and the test."""
    return FakeDraftingEngine()


@pytest.fixture
def app(db_session: Session, engine: FakeDraftingEngine) -> Iterator[FastAPI]:
    """The real app wired to the test's session, the fake engine and a recording queue."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    real_app.dependency_overrides[get_review_engine] = lambda: engine
    real_app.dependency_overrides[get_regenerate_queue] = RecordingSequenceQueue
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User | None) -> TestClient:
    """A client signed in as the user through a real session cookie (or anonymous)."""
    client = CsrfTestClient(app)
    if user is not None:
        token, _ = services.create_session(session, user)
        client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _drafts(session: Session, sequence: EmailSequence) -> dict[str, EmailDraft]:
    """The sequence's drafts keyed by step value."""
    rows = session.scalars(select(EmailDraft).where(EmailDraft.sequence_id == sequence.id))
    return {draft.step.value: draft for draft in rows}


def _edit(client: TestClient, sequence: EmailSequence, step: int = 1, **sections: str):
    """PATCH the AI sections of one email."""
    return client.patch(
        f"{SEQUENCES_URL}/{sequence.id}/emails/{step}", json={"ai_sections": sections}
    )


def test_anonymous_user_gets_401(db_session: Session, app: FastAPI) -> None:
    """Without a session the queue answers 401."""
    assert _client(db_session, app, None).get(SEQUENCES_URL).status_code == 401


def test_detail_shows_three_emails_checks_and_guidance(db_session: Session, app: FastAPI) -> None:
    """The owner sees the three emails, each with its check results, and the applied guidance."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)

    response = _client(db_session, app, rep).get(f"{SEQUENCES_URL}/{sequence.id}")

    assert response.status_code == 200
    body = response.json()
    assert [email["step"] for email in body["emails"]] == [1, 2, 3]
    assert body["emails"][0]["ai_sections"] == {"opening": "Opening 1", "subject": "A subject"}
    assert body["emails"][0]["checks"][0]["check"] == "required_sections"
    assert body["guidance"] == {
        "voice_tone": "warm",
        "size_profile": "mid-market",
        "industry_profile": "IT",
    }
    assert body["summary"]["status"] == "ready"
    assert body["summary"]["lead_name"] == "Ada Doe"


def test_detail_holds_no_contact_details(db_session: Session, app: FastAPI) -> None:
    """The response never carries an email address, phone number or LinkedIn field."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)

    text = _client(db_session, app, rep).get(f"{SEQUENCES_URL}/{sequence.id}").text

    assert "@" not in text
    for forbidden in ("phone", "linkedin", "email_address"):
        assert forbidden not in text.lower()


def test_queue_lists_only_own_sequences_with_counts(db_session: Session, app: FastAPI) -> None:
    """A rep's queue holds own sequences only, with warning and failure counts and filters."""
    rep = make_user(db_session)
    clean = make_reviewable_sequence(db_session, owner=rep)
    warned = make_reviewable_sequence(
        db_session, owner=rep, draft_status=DraftValidationStatus.WARNING
    )
    make_reviewable_sequence(db_session)  # another rep's
    client = _client(db_session, app, rep)

    body = client.get(SEQUENCES_URL).json()

    assert body["total"] == 2
    by_id = {item["id"]: item for item in body["items"]}
    assert by_id[str(clean.id)]["warning_count"] == 0
    assert by_id[str(warned.id)]["warning_count"] == 3
    only_ready = client.get(SEQUENCES_URL, params={"status": "ready"}).json()
    assert only_ready["total"] == 2
    assert client.get(SEQUENCES_URL, params={"status": "approved"}).json()["total"] == 0


def test_manager_reads_everything_but_changes_nothing(db_session: Session, app: FastAPI) -> None:
    """A manager lists and opens any sequence, but every change answers 403."""
    sequence = make_reviewable_sequence(db_session)
    client = _client(db_session, app, make_user(db_session, role=UserRole.MANAGER))

    assert client.get(SEQUENCES_URL).json()["total"] >= 1
    assert client.get(f"{SEQUENCES_URL}/{sequence.id}").status_code == 200
    assert _edit(client, sequence, opening="x").status_code == 403
    assert client.post(f"{SEQUENCES_URL}/{sequence.id}/approve").status_code == 403
    assert client.post(f"{SEQUENCES_URL}/{sequence.id}/reject").status_code == 403
    assert client.post(f"{SEQUENCES_URL}/{sequence.id}/regenerate", json={}).status_code == 403
    assert (
        client.post(SEQUENCES_URL + "/bulk-approve", json={"sequence_ids": [str(uuid.uuid4())]})
    ).status_code == 403


def test_admin_edits_and_regenerates_but_never_approves_or_rejects(
    db_session: Session, app: FastAPI
) -> None:
    """T-206: an admin edits and regenerates any rep's sequence; approve and reject stay 403."""
    sequence = make_reviewable_sequence(db_session)
    client = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))

    assert client.get(f"{SEQUENCES_URL}/{sequence.id}").status_code == 200
    assert _edit(client, sequence, opening="x").status_code == 200
    assert client.post(f"{SEQUENCES_URL}/{sequence.id}/approve").status_code == 403
    assert client.post(f"{SEQUENCES_URL}/{sequence.id}/reject").status_code == 403
    assert client.post(f"{SEQUENCES_URL}/{sequence.id}/undo-approval").status_code == 403
    bulk = client.post(SEQUENCES_URL + "/bulk-approve", json={"sequence_ids": [str(sequence.id)]})
    assert bulk.json()["approved"] == []  # the sequence is not the admin's to approve
    assert client.post(f"{SEQUENCES_URL}/{sequence.id}/regenerate", json={}).status_code == 200


def test_another_rep_cannot_see_or_change_a_sequence(db_session: Session, app: FastAPI) -> None:
    """Another rep's sequence looks missing: 404 for reading, editing and approving."""
    sequence = make_reviewable_sequence(db_session)
    client = _client(db_session, app, make_user(db_session))

    assert client.get(f"{SEQUENCES_URL}/{sequence.id}").status_code == 404
    assert _edit(client, sequence, opening="x").status_code == 404
    assert client.post(f"{SEQUENCES_URL}/{sequence.id}/approve").status_code == 404


def test_edit_rebuilds_the_text_and_keeps_the_earlier_one(
    db_session: Session, app: FastAPI
) -> None:
    """An edit changes the AI section, rebuilds body and subject and records what was replaced."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)

    response = _edit(_client(db_session, app, rep), sequence, opening="  A better opening  ")

    assert response.status_code == 200
    first = response.json()["emails"][0]
    assert first["ai_sections"]["opening"] == "A better opening"
    assert first["body"] == "Hi Ada, A better opening"
    assert first["has_history"] is True
    draft = _drafts(db_session, sequence)["first_email"]
    assert draft.edit_history[0]["previous"] == {"opening": "Opening 1"}
    assert draft.edit_history[0]["by"] == str(rep.id)


def test_tampered_edit_naming_a_fixed_section_is_refused_and_changes_nothing(
    db_session: Session, app: FastAPI
) -> None:
    """A crafted request that names a fixed section answers 422 and leaves the email untouched."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)
    client = _client(db_session, app, rep)
    before = _drafts(db_session, sequence)["first_email"].body

    for sections in ({"signature": "Evil"}, {"opening": "ok", "greeting": "Dear all"}):
        assert _edit(client, sequence, **sections).status_code == 422

    draft = _drafts(db_session, sequence)["first_email"]
    assert draft.body == before
    assert draft.edit_history == []


@pytest.mark.parametrize(
    "payload",
    [
        {"ai_sections": {"opening": "x"}, "body": "Replaced text"},
        {"ai_sections": {"opening": "x"}, "validation_status": "passed"},
        {"body": "Replaced text"},
        {"ai_sections": {}},
        {"ai_sections": {"Bad Name!": "x"}},
    ],
    ids=["extra body", "extra status", "no sections key", "empty sections", "bad section name"],
)
def test_edit_request_shape_is_enforced(
    db_session: Session, app: FastAPI, payload: dict[str, object]
) -> None:
    """Extra fields (a body, a status), no sections and malformed names are rejected with 422."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)

    response = _client(db_session, app, rep).patch(
        f"{SEQUENCES_URL}/{sequence.id}/emails/1", json=payload
    )

    assert response.status_code == 422


def test_edit_revalidates_and_a_failed_check_needs_attention(
    db_session: Session, app: FastAPI
) -> None:
    """After an edit the checks run again: a failure replaces the old results."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)

    response = _edit(_client(db_session, app, rep), sequence, opening="FAILME now")

    body = response.json()
    assert body["emails"][0]["validation_status"] == "failed"
    assert body["summary"]["status"] == "needs_attention"
    draft = _drafts(db_session, sequence)["first_email"]
    results = db_session.scalars(
        select(ValidationResult).where(ValidationResult.draft_id == draft.id)
    ).all()
    assert len(results) == 9  # the old single result was replaced by the nine new ones


def test_fixing_a_failed_draft_makes_the_sequence_ready_again(
    db_session: Session, app: FastAPI
) -> None:
    """An edit that passes the checks takes a Needs-attention sequence back to Ready."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(
        db_session,
        owner=rep,
        status=SequenceStatus.NEEDS_ATTENTION,
        draft_status=DraftValidationStatus.FAILED,
    )
    client = _client(db_session, app, rep)

    for step in (1, 2, 3):  # the failed status is stored on every draft; fix each email
        response = _edit(client, sequence, step=step, opening=f"Fixed opening {step}")

    assert response.json()["summary"]["status"] == "ready"


def test_edit_that_changes_nothing_writes_no_history_and_no_audit(
    db_session: Session, app: FastAPI
) -> None:
    """Sending the same text again is a no-op: no history entry and no audit row."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)

    response = _edit(_client(db_session, app, rep), sequence, opening="Opening 1")

    assert response.status_code == 200
    assert _drafts(db_session, sequence)["first_email"].edit_history == []
    assert (
        db_session.scalars(select(AuditLog).where(AuditLog.action == "sequence.edited")).all() == []
    )


def test_edit_writes_one_audit_event_without_email_text(db_session: Session, app: FastAPI) -> None:
    """The audit row holds ids, the step and counts, never the text of the email."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)

    _edit(_client(db_session, app, rep), sequence, opening="Secret wording 12345")

    rows = db_session.scalars(select(AuditLog).where(AuditLog.action == "sequence.edited")).all()
    assert len(rows) == 1
    assert rows[0].object_id == str(sequence.id)
    assert "Secret wording" not in str(rows[0].summary)
    assert rows[0].summary == {"step": 1, "sections_changed": 1, "validation_status": "passed"}


@pytest.mark.parametrize(
    "status",
    [SequenceStatus.GENERATING, SequenceStatus.APPROVED, SequenceStatus.REJECTED],
)
def test_edit_is_refused_unless_the_sequence_is_open_for_review(
    db_session: Session, app: FastAPI, status: SequenceStatus
) -> None:
    """A generating, approved or rejected sequence cannot be edited (409)."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep, status=status)

    assert _edit(_client(db_session, app, rep), sequence, opening="x").status_code == 409


def test_edit_of_an_unknown_step_or_missing_draft_answers_404(
    db_session: Session, app: FastAPI
) -> None:
    """Step 4 does not exist (422 from the path) and a sequence without drafts answers 404."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)
    empty = make_reviewable_sequence(db_session, campaign=make_campaign(db_session, owner=rep))
    db_session.query(EmailDraft).filter(EmailDraft.sequence_id == empty.id).delete()
    client = _client(db_session, app, rep)

    assert _edit(client, sequence, step=4, opening="x").status_code == 422
    assert _edit(client, empty, opening="x").status_code == 404
