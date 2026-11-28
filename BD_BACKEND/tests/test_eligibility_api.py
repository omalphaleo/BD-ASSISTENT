"""Tests for GET /people/{person_id}/eligibility in app.compliance.eligibility_api (M3-B7).

Needed because the lead page shows "why can't I contact this person?" from this route: a clean
lead must read as eligible, each blocking reason must come back as its code in the documented
order, an unverified address must warn without blocking, every role may read it (D-001), an
unknown id must answer a fixed 404, and the route must never write (no audit event). The API
tests use the real app with the test's rolled-back session. All data is synthetic.
"""

from collections.abc import Iterator
from datetime import timedelta

import pytest
from csrf_client import CsrfTestClient
from factories.compliance import make_opt_out
from factories.core import make_user
from factories.leads import make_person, make_person_email
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.compliance.contracts import EligibilityReason, EligibilityWarning
from app.config import get_settings
from app.core import services
from app.core.clock import now
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app

ADDRESS = "lead@acme.example"


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, role: UserRole | None) -> TestClient:
    """A client signed in as a new user of the role (or anonymous when role is None)."""
    client = CsrfTestClient(app)
    if role is not None:
        user: User = make_user(session, role=role)
        token, _ = services.create_session(session, user)
        client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _clean_lead(session: Session, **overrides: object):  # noqa: ANN202 - test helper
    """A lead with one verified work address and no other facts (passes every rule)."""
    person = make_person(session, **overrides)
    make_person_email(
        session,
        person=person,
        address=ADDRESS,
        normalized_address=ADDRESS,
        verification_status="verified",
        is_primary=True,
    )
    return person


def test_clean_lead_is_eligible(app: FastAPI, db_session: Session) -> None:
    """A clean lead answers eligible with no reasons and no warnings."""
    person = _clean_lead(db_session)

    response = _client(db_session, app, UserRole.REP).get(f"/people/{person.id}/eligibility")

    assert response.status_code == 200
    assert response.json() == {"eligible": True, "reasons": [], "warnings": []}


def test_opted_out_lead_is_blocked_with_the_reason_code(app: FastAPI, db_session: Session) -> None:
    """An active opt-out on the lead's address gives eligible false and the opted_out code."""
    person = _clean_lead(db_session)
    make_opt_out(db_session, email_normalized=ADDRESS)

    body = _client(db_session, app, UserRole.REP).get(f"/people/{person.id}/eligibility").json()

    assert body["eligible"] is False
    assert body["reasons"] == [EligibilityReason.OPTED_OUT.value]


def test_several_reasons_come_back_in_the_service_order(app: FastAPI, db_session: Session) -> None:
    """Opted out and replied together are listed in EligibilityReason order."""
    person = _clean_lead(db_session, replied_at=now() - timedelta(days=200))
    make_opt_out(db_session, email_normalized=ADDRESS)

    body = _client(db_session, app, UserRole.MANAGER).get(f"/people/{person.id}/eligibility").json()

    assert body["reasons"] == [
        EligibilityReason.OPTED_OUT.value,
        EligibilityReason.REPLIED.value,
    ]


def test_unverified_address_warns_without_blocking(app: FastAPI, db_session: Session) -> None:
    """An unverified work address keeps the lead eligible and adds the unverified_email warning."""
    person = make_person(db_session)
    make_person_email(db_session, person=person, address=ADDRESS, normalized_address=ADDRESS)

    body = _client(db_session, app, UserRole.REP).get(f"/people/{person.id}/eligibility").json()

    assert body["eligible"] is True
    assert body["warnings"] == [EligibilityWarning.UNVERIFIED_EMAIL.value]


def test_every_role_may_read_it(app: FastAPI, db_session: Session) -> None:
    """Rep, manager and admin all get 200 (D-001)."""
    person = _clean_lead(db_session)

    for role in (UserRole.REP, UserRole.MANAGER, UserRole.ADMIN):
        response = _client(db_session, app, role).get(f"/people/{person.id}/eligibility")
        assert response.status_code == 200


def test_anonymous_caller_is_refused(app: FastAPI, db_session: Session) -> None:
    """Without a session cookie the route answers 401."""
    person = _clean_lead(db_session)

    assert _client(db_session, app, None).get(f"/people/{person.id}/eligibility").status_code == 401


def test_unknown_lead_answers_a_fixed_404(app: FastAPI, db_session: Session) -> None:
    """An id that matches no lead answers 404 with the fixed message."""
    response = _client(db_session, app, UserRole.REP).get(
        "/people/00000000-0000-0000-0000-000000000000/eligibility"
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "Lead not found"}


def test_reading_eligibility_writes_no_audit_event(app: FastAPI, db_session: Session) -> None:
    """The route only reads: the audit log has the same number of rows before and after."""
    person = _clean_lead(db_session)
    client = _client(db_session, app, UserRole.REP)
    before = db_session.scalar(select(func.count()).select_from(AuditLog))

    client.get(f"/people/{person.id}/eligibility")

    assert db_session.scalar(select(func.count()).select_from(AuditLog)) == before
