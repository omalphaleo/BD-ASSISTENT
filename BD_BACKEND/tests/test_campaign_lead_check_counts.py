"""Tests for the per-lead warning and failure counts on GET /campaigns/{id}/leads.

Needed so the campaign detail screen can mark a Ready lead whose drafts warned or failed, which
is exactly the lead "Approve all" skips (D-091). The counts come from the stored draft results.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import make_campaign, make_reviewable_sequence
from factories.core import make_user
from fastapi import FastAPI
from sqlalchemy.orm import Session

from app.campaigns.models import CampaignStatus, DraftValidationStatus
from app.config import get_settings
from app.core import services
from app.db import get_session
from app.main import app as real_app


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def test_lead_list_counts_warning_and_failed_drafts_per_sequence(
    db_session: Session, app: FastAPI
) -> None:
    """A clean sequence reports 0/0, a warned one 3 warnings, a failed one 3 failures."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.AWAITING_REVIEW)
    clean = make_reviewable_sequence(db_session, campaign=campaign)
    warned = make_reviewable_sequence(
        db_session, campaign=campaign, draft_status=DraftValidationStatus.WARNING
    )
    failed = make_reviewable_sequence(
        db_session, campaign=campaign, draft_status=DraftValidationStatus.FAILED
    )
    db_session.commit()

    client = CsrfTestClient(app)
    token, _ = services.create_session(db_session, rep)
    client.cookies.set(get_settings().session_cookie_name, token)
    response = client.get(f"/campaigns/{campaign.id}/leads")

    assert response.status_code == 200
    counts = {
        item["sequence_id"]: (item["warning_count"], item["failure_count"])
        for item in response.json()["items"]
    }
    assert counts[str(clean.id)] == (0, 0)
    assert counts[str(warned.id)] == (3, 0)
    assert counts[str(failed.id)] == (0, 3)
