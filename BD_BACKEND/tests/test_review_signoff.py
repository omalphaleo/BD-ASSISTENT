"""Tests for the admin draft sign-off that gates the rep's approve actions (T-205, T-211).

Needed because the rule "a rep may not approve until an admin has reviewed and approved the
drafts" must hold on the server, not only in the UI: every rep approve path is refused without
the sign-off, only an admin can give it, an admin may edit any rep's drafts, and any later edit
or regenerate takes the sign-off away again. A scripted fake engine stands in for the drafting
engine; all data is synthetic.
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
from app.campaigns.models import Campaign, CampaignStatus, EmailSequence, SequenceStatus
from app.campaigns.review_api import get_regenerate_queue, get_review_engine
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app

SEQUENCES_URL = "/sequences"
CAMPAIGNS_URL = "/campaigns"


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


def _unsigned_campaign(session: Session, rep: User) -> Campaign:
    """A campaign awaiting review whose drafts no admin has approved yet."""
    return make_campaign(
        session, owner=rep, status=CampaignStatus.AWAITING_REVIEW, drafts_approved_at=None
    )


def _signed_off(session: Session, campaign: Campaign) -> bool:
    """Whether the stored campaign carries an admin sign-off."""
    session.expire_all()
    return session.get(Campaign, campaign.id).drafts_approved_at is not None


def _audit(session: Session, action: str) -> list[AuditLog]:
    """The audit rows of one action."""
    return list(session.scalars(select(AuditLog).where(AuditLog.action == action)))


def test_rep_cannot_approve_before_the_admin_signs_off(db_session: Session, app: FastAPI) -> None:
    """Single, bulk and approve-ready all refuse the rep while the campaign is unsigned."""
    rep = make_user(db_session)
    campaign = _unsigned_campaign(db_session, rep)
    sequence = make_reviewable_sequence(db_session, campaign=campaign)
    client = _client(db_session, app, rep)

    single = client.post(f"{SEQUENCES_URL}/{sequence.id}/approve")
    bulk = client.post(f"{SEQUENCES_URL}/bulk-approve", json={"sequence_ids": [str(sequence.id)]})
    ready = client.post(f"{CAMPAIGNS_URL}/{campaign.id}/approve-ready")

    assert single.status_code == 409
    assert bulk.json()["approved"] == []
    assert bulk.json()["skipped"][0]["reason"] == "awaiting_admin_approval"
    assert ready.status_code == 409
    db_session.expire_all()
    assert db_session.get(EmailSequence, sequence.id).status is SequenceStatus.READY


def test_admin_sign_off_unlocks_the_rep_approval(db_session: Session, app: FastAPI) -> None:
    """After the admin signs off, the rep's approve works and the sign-off is audited."""
    rep = make_user(db_session)
    admin = make_user(db_session, role=UserRole.ADMIN)
    campaign = _unsigned_campaign(db_session, rep)
    sequence = make_reviewable_sequence(db_session, campaign=campaign)

    signoff = _client(db_session, app, admin).post(f"{CAMPAIGNS_URL}/{campaign.id}/approve-drafts")
    approve = _client(db_session, app, rep).post(f"{SEQUENCES_URL}/{sequence.id}/approve")

    assert signoff.status_code == 200
    assert signoff.json()["drafts_approved"] is True
    assert approve.status_code == 200
    assert len(_audit(db_session, "campaign.drafts_approved")) == 1


def test_only_an_admin_can_sign_off(db_session: Session, app: FastAPI) -> None:
    """The owning rep and a manager are refused; the campaign stays unsigned."""
    rep = make_user(db_session)
    manager = make_user(db_session, role=UserRole.MANAGER)
    campaign = _unsigned_campaign(db_session, rep)

    rep_answer = _client(db_session, app, rep).post(f"{CAMPAIGNS_URL}/{campaign.id}/approve-drafts")
    manager_answer = _client(db_session, app, manager).post(
        f"{CAMPAIGNS_URL}/{campaign.id}/approve-drafts"
    )

    assert rep_answer.status_code == 403
    assert manager_answer.status_code == 403
    assert not _signed_off(db_session, campaign)


def test_sign_off_needs_a_campaign_awaiting_review(db_session: Session, app: FastAPI) -> None:
    """A campaign that is still generating cannot be signed off (409)."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    campaign = make_campaign(
        db_session, status=CampaignStatus.GENERATING, drafts_approved_at=None
    )

    answer = _client(db_session, app, admin).post(f"{CAMPAIGNS_URL}/{campaign.id}/approve-drafts")

    assert answer.status_code == 409


def test_admin_edits_any_reps_draft_but_cannot_approve_it(
    db_session: Session, app: FastAPI
) -> None:
    """An admin edit succeeds on another rep's sequence; the admin's own approve is refused."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    sequence = make_reviewable_sequence(db_session)  # another user's signed-off campaign
    client = _client(db_session, app, admin)

    edit = client.patch(
        f"{SEQUENCES_URL}/{sequence.id}/emails/1", json={"ai_sections": {"opening": "Admin text"}}
    )
    approve = client.post(f"{SEQUENCES_URL}/{sequence.id}/approve")

    assert edit.status_code == 200
    assert approve.status_code == 403


def test_a_manager_still_cannot_edit(db_session: Session, app: FastAPI) -> None:
    """Managers stay read-only: the edit answers 403."""
    manager = make_user(db_session, role=UserRole.MANAGER)
    sequence = make_reviewable_sequence(db_session)

    edit = _client(db_session, app, manager).patch(
        f"{SEQUENCES_URL}/{sequence.id}/emails/1", json={"ai_sections": {"opening": "Nope"}}
    )

    assert edit.status_code == 403


def test_an_edit_after_sign_off_clears_it(db_session: Session, app: FastAPI) -> None:
    """A rep's changed text revokes the sign-off, so the admin must approve again."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.AWAITING_REVIEW)
    sequence = make_reviewable_sequence(db_session, campaign=campaign)
    assert _signed_off(db_session, campaign)

    edit = _client(db_session, app, rep).patch(
        f"{SEQUENCES_URL}/{sequence.id}/emails/1", json={"ai_sections": {"opening": "New text"}}
    )

    assert edit.status_code == 200
    assert not _signed_off(db_session, campaign)
    assert len(_audit(db_session, "campaign.drafts_signoff_cleared")) == 1


def test_regenerate_after_sign_off_clears_it(db_session: Session, app: FastAPI) -> None:
    """Writing the sequence again also revokes the sign-off."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.AWAITING_REVIEW)
    sequence = make_reviewable_sequence(db_session, campaign=campaign)

    answer = _client(db_session, app, rep).post(f"{SEQUENCES_URL}/{sequence.id}/regenerate")

    assert answer.status_code == 200
    assert not _signed_off(db_session, campaign)
