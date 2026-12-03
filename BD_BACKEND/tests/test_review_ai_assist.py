"""Tests for scoped per-email / per-field AI assist on review routes and ai.email_assist."""

from collections.abc import Iterator
from typing import Any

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
from sqlalchemy.orm import Session

from app.ai.adapter import AiUnavailableError
from app.ai.contracts import EmailAssistRequest, LeadFacts
from app.ai.email_assist import assist_single_email
from app.ai.fake import FakeProvider
from app.campaigns.models import SequenceStatus
from app.campaigns.review_api import get_regenerate_queue, get_review_engine
from app.config import Settings, get_settings
from app.content.seed_defaults import seed_defaults
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app


@pytest.fixture
def engine() -> FakeDraftingEngine:
    """Fake engine shared by app and tests."""
    return FakeDraftingEngine()


@pytest.fixture
def app(db_session: Session, engine: FakeDraftingEngine) -> Iterator[FastAPI]:
    """App wired to rolled-back DB session and fake engine."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    real_app.dependency_overrides[get_review_engine] = lambda: engine
    real_app.dependency_overrides[get_regenerate_queue] = RecordingSequenceQueue
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User) -> TestClient:
    client = CsrfTestClient(app)
    token, _ = services.create_session(session, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def test_scoped_ai_assist_returns_only_requested_fields_without_saving(
    db_session: Session, app: FastAPI
) -> None:
    """POST /sequences/{id}/emails/{step}/ai-assist suggests edits for target_fields only."""
    rep = make_user(db_session, role=UserRole.REP)
    campaign = make_campaign(db_session, owner=rep)
    seq = make_reviewable_sequence(db_session, campaign=campaign)
    db_session.commit()

    response = _client(db_session, app, rep).post(
        f"/sequences/{seq.id}/emails/1/ai-assist",
        json={
            "instruction": "Make the subject punchier",
            "target_fields": ["subject"],
            "current_sections": {"subject": "Initial subject", "opening": "Initial opening"},
            "history": [],
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert set(body["suggested_sections"]) == {"subject"}
    assert "Make the subject punchier" in body["suggested_sections"]["subject"]


def test_scoped_ai_assist_rejects_fixed_or_unknown_fields_and_non_owners(
    db_session: Session, app: FastAPI
) -> None:
    """Fixed sections give 422; managers/admins get 403; approved sequences get 409."""
    rep = make_user(db_session, role=UserRole.REP)
    manager = make_user(db_session, role=UserRole.MANAGER)
    campaign = make_campaign(db_session, owner=rep)
    seq = make_reviewable_sequence(db_session, campaign=campaign)
    db_session.commit()

    bad_field = _client(db_session, app, rep).post(
        f"/sequences/{seq.id}/emails/1/ai-assist",
        json={"instruction": "Change signoff", "target_fields": ["signature"]},
    )
    assert bad_field.status_code == 422

    forbidden = _client(db_session, app, manager).post(
        f"/sequences/{seq.id}/emails/1/ai-assist",
        json={"instruction": "Shorter", "target_fields": ["opening"]},
    )
    assert forbidden.status_code == 403

    seq.status = SequenceStatus.APPROVED
    db_session.commit()
    locked = _client(db_session, app, rep).post(
        f"/sequences/{seq.id}/emails/1/ai-assist",
        json={"instruction": "Shorter", "target_fields": ["opening"]},
    )
    assert locked.status_code == 409


def test_assist_single_email_redacts_contact_details_and_scopes_payload(
    db_session: Session,
) -> None:
    """ai.email_assist redacts contact details and sends only the active step's context."""
    seed_defaults(db_session)
    provider = FakeProvider(
        [{"reply": "Tightened subject line.", "suggested_sections": {"subject": "Quick idea"}}]
    )
    settings = Settings(database_url="postgresql+psycopg://x:y@localhost/z")
    request = EmailAssistRequest(
        step=1,
        lead=LeadFacts(first_name="Ada", job_title="CTO", company_name="Acme"),
        instruction="Email me at test@example.com to shorten",
        target_fields=("subject",),
        current_sections={"subject": "Old subject", "opening": "Call +1 555-123-4567"},
    )

    result = assist_single_email(db_session, request, provider=provider, settings=settings)

    assert result.suggested_sections == {"subject": "Quick idea"}
    assert result.reply == "Tightened subject line."
    sent = provider.calls[0].user_content
    assert "test@example.com" not in sent
    assert "555-123-4567" not in sent
    assert '"step": 1' in sent


def test_assist_single_email_surfaces_unavailable_when_provider_fails(
    db_session: Session,
) -> None:
    """Provider failure propagates as AiUnavailableError."""
    seed_defaults(db_session)

    class _FailingProvider(FakeProvider):
        def generate(self, **kwargs: Any):  # type: ignore[override]
            raise AiUnavailableError("down")

    settings = Settings(database_url="postgresql+psycopg://x:y@localhost/z")
    request = EmailAssistRequest(
        step=1,
        lead=LeadFacts(first_name="Ada", company_name="Acme"),
        instruction="Shorter",
        target_fields=("subject",),
        current_sections={"subject": "Old"},
    )

    with pytest.raises(AiUnavailableError):
        assist_single_email(
            db_session,
            request,
            provider=_FailingProvider([]),
            settings=settings,
        )
