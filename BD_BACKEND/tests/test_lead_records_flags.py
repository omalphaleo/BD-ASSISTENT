"""Tests for the lead status flags in app.leads.flags and the /people/{id}/flags routes (M3-B2).

Needed because flags drive search badges and eligibility (D-022, D-101): a flag must be set at
most once per lead, clearing must delete the row, every change must leave a timeline event and
an audit event holding the flag name and ids only, and the routes must answer fixed messages.
The API tests use the real app with the test's rolled-back session. All data is synthetic.
"""

import uuid
from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.core import make_user
from factories.leads import make_lead_status_flag, make_person
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.services import AuditAction
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.leads import flags
from app.leads.flags import FlagAlreadySetError, FlagNotSetError, PersonNotFoundError
from app.leads.models import LeadEvent, LeadStatusFlag, LeadStatusFlagType
from app.main import app as real_app

QUALIFIED = LeadStatusFlagType.QUALIFIED
PARTNER = LeadStatusFlagType.PARTNER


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


def _rep(session: Session) -> User:
    """A synthetic rep."""
    return make_user(session, role=UserRole.REP)


def _events(session: Session, person_id: uuid.UUID) -> list[LeadEvent]:
    """The timeline events of one person, oldest first."""
    return list(
        session.scalars(
            select(LeadEvent)
            .where(LeadEvent.person_id == person_id)
            .order_by(LeadEvent.occurred_at, LeadEvent.id)
        )
    )


# --- service -------------------------------------------------------------------------------


def test_set_flag_stores_who_and_when_and_returns_all_flags(db_session: Session) -> None:
    """Setting a flag records the setter and returns every flag now set on the lead."""
    rep = _rep(db_session)
    person = make_person(db_session)
    make_lead_status_flag(db_session, person=person, flag_type=PARTNER)

    rows = flags.set_flag(db_session, rep, person.id, QUALIFIED)

    assert {row.flag_type for row in rows} == {PARTNER, QUALIFIED}
    qualified = next(row for row in rows if row.flag_type is QUALIFIED)
    assert qualified.set_by == rep.id
    assert qualified.set_at is not None


@pytest.mark.parametrize("flag_type", list(LeadStatusFlagType))
def test_every_flag_type_can_be_set(db_session: Session, flag_type: LeadStatusFlagType) -> None:
    """All six flags of D-101 can be set; any combination is allowed."""
    person = make_person(db_session)

    rows = flags.set_flag(db_session, _rep(db_session), person.id, flag_type)

    assert [row.flag_type for row in rows] == [flag_type]


def test_set_flag_twice_is_refused_and_leaves_one_row(db_session: Session) -> None:
    """A second set raises FlagAlreadySetError; the session stays usable and one row remains."""
    rep = _rep(db_session)
    person = make_person(db_session)
    flags.set_flag(db_session, rep, person.id, QUALIFIED)

    with pytest.raises(FlagAlreadySetError):
        flags.set_flag(db_session, rep, person.id, QUALIFIED)

    assert len(flags.list_flags(db_session, rep, person.id)) == 1


def test_set_flag_writes_a_timeline_event_and_an_audit_event(db_session: Session) -> None:
    """flag.set and lead.flag_set hold the flag name and ids only, not lead data."""
    rep = _rep(db_session)
    person = make_person(db_session)

    flags.set_flag(db_session, rep, person.id, QUALIFIED, ip_address="1.2.3.4")

    (event,) = _events(db_session, person.id)
    assert event.event_type == "flag.set"
    assert event.detail == {"flag_type": "qualified"}
    assert event.actor_id == rep.id
    (audit,) = db_session.scalars(
        select(AuditLog).where(AuditLog.action == AuditAction.LEAD_FLAG_SET)
    ).all()
    assert audit.actor_user_id == rep.id
    assert audit.object_id == str(person.id)
    assert audit.summary == {"flag_type": "qualified"}
    assert audit.ip_address == "1.2.3.4"


def test_clear_flag_deletes_the_row_and_keeps_the_others(db_session: Session) -> None:
    """Clearing removes only that flag (D-008) and returns the rest."""
    rep = _rep(db_session)
    person = make_person(db_session)
    make_lead_status_flag(db_session, person=person, flag_type=QUALIFIED)
    make_lead_status_flag(db_session, person=person, flag_type=PARTNER)

    rows = flags.clear_flag(db_session, rep, person.id, QUALIFIED)

    assert [row.flag_type for row in rows] == [PARTNER]
    remaining = db_session.scalars(
        select(LeadStatusFlag.flag_type).where(LeadStatusFlag.person_id == person.id)
    ).all()
    assert remaining == [PARTNER]


def test_clear_flag_writes_a_timeline_event_and_an_audit_event(db_session: Session) -> None:
    """flag.cleared and lead.flag_cleared are written with the flag name only."""
    rep = _rep(db_session)
    person = make_person(db_session)
    make_lead_status_flag(db_session, person=person, flag_type=QUALIFIED)

    flags.clear_flag(db_session, rep, person.id, QUALIFIED)

    (event,) = _events(db_session, person.id)
    assert event.event_type == "flag.cleared"
    assert event.detail == {"flag_type": "qualified"}
    (audit,) = db_session.scalars(
        select(AuditLog).where(AuditLog.action == AuditAction.LEAD_FLAG_CLEARED)
    ).all()
    assert audit.summary == {"flag_type": "qualified"}


def test_clear_a_flag_that_is_not_set_is_refused(db_session: Session) -> None:
    """Clearing an unset flag raises FlagNotSetError and writes no event."""
    person = make_person(db_session)

    with pytest.raises(FlagNotSetError):
        flags.clear_flag(db_session, _rep(db_session), person.id, QUALIFIED)

    assert _events(db_session, person.id) == []


def test_unknown_person_raises_not_found(db_session: Session) -> None:
    """List, set and clear on an id that does not exist raise PersonNotFoundError."""
    rep = _rep(db_session)
    missing = uuid.uuid4()

    with pytest.raises(PersonNotFoundError):
        flags.list_flags(db_session, rep, missing)
    with pytest.raises(PersonNotFoundError):
        flags.set_flag(db_session, rep, missing, QUALIFIED)
    with pytest.raises(PersonNotFoundError):
        flags.clear_flag(db_session, rep, missing, QUALIFIED)


def test_an_inactive_user_is_refused(db_session: Session) -> None:
    """The service re-checks the permission: a disabled account cannot set a flag."""
    from app.core.permissions import PermissionDeniedError

    person = make_person(db_session)
    disabled = make_user(db_session, role=UserRole.ADMIN, is_active=False)

    with pytest.raises(PermissionDeniedError):
        flags.set_flag(db_session, disabled, person.id, QUALIFIED)

    assert flags.list_flags(db_session, _rep(db_session), person.id) == []


# --- routes --------------------------------------------------------------------------------


def _url(person_id: uuid.UUID, flag_type: str | None = None) -> str:
    """The flags URL of a person, optionally for one flag."""
    base = f"/people/{person_id}/flags"
    return base if flag_type is None else f"{base}/{flag_type}"


def test_anonymous_callers_are_refused(app: FastAPI, db_session: Session) -> None:
    """Without a session cookie nothing is allowed: 401, or 403 from the CSRF check on writes."""
    person = make_person(db_session)
    client = _client(db_session, app, None)

    assert client.get(_url(person.id)).status_code == 401
    assert client.post(_url(person.id), json={"flag_type": "qualified"}).status_code in {401, 403}
    assert client.delete(_url(person.id, "qualified")).status_code in {401, 403}


@pytest.mark.parametrize("role", list(UserRole))
def test_every_role_can_list_set_and_clear(
    app: FastAPI, db_session: Session, role: UserRole
) -> None:
    """Rep, manager and admin may all list, set and clear flags (D-101)."""
    person = make_person(db_session)
    client = _client(db_session, app, role)

    assert client.get(_url(person.id)).json() == {"items": []}
    created = client.post(_url(person.id), json={"flag_type": "qualified"})
    assert created.status_code == 200
    assert [item["flag_type"] for item in created.json()["items"]] == ["qualified"]
    cleared = client.delete(_url(person.id, "qualified"))
    assert cleared.status_code == 200
    assert cleared.json() == {"items": []}


def test_routes_answer_fixed_messages(app: FastAPI, db_session: Session) -> None:
    """Unknown lead is 404, a repeated set is 409 and clearing an unset flag is 409."""
    person = make_person(db_session)
    client = _client(db_session, app, UserRole.REP)
    missing = uuid.uuid4()

    unknown = client.post(_url(missing), json={"flag_type": "qualified"})
    first = client.post(_url(person.id), json={"flag_type": "partner"})
    again = client.post(_url(person.id), json={"flag_type": "partner"})
    not_set = client.delete(_url(person.id, "competitor"))

    assert (unknown.status_code, unknown.json()) == (404, {"detail": "Lead not found"})
    assert first.status_code == 200
    assert (again.status_code, again.json()) == (409, {"detail": "This flag is already set."})
    assert (not_set.status_code, not_set.json()) == (409, {"detail": "This flag is not set."})


def test_an_unknown_flag_name_is_a_validation_error(app: FastAPI, db_session: Session) -> None:
    """A flag name outside the six is rejected with 422 on set and on clear."""
    person = make_person(db_session)
    client = _client(db_session, app, UserRole.REP)

    assert client.post(_url(person.id), json={"flag_type": "vip"}).status_code == 422
    assert client.delete(_url(person.id, "vip")).status_code == 422
