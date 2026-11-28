"""Tests for the lead and company record views in app.leads.records and their routes (M3-B5).

Needed because these views feed the lead page and the company page: every address, phone and
profile must show, the opt-out banner must list exactly the lead's own addresses that have an
active opt-out, the timeline must be newest first with its actor, the company page must list its
people, and every route must answer fixed messages. Everything is read-only and open to every
role (D-001). The API tests use the real app with the test's rolled-back session. All data is
synthetic.
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from csrf_client import CsrfTestClient
from factories.compliance import make_opt_out
from factories.core import make_user
from factories.leads import (
    make_company,
    make_contact_channel,
    make_lead_event,
    make_person,
    make_person_email,
    make_person_phone,
    make_social_profile,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.core.permissions import PermissionDeniedError
from app.db import get_session
from app.leads import records
from app.leads.flags import PersonNotFoundError
from app.leads.records import CompanyNotFoundError
from app.main import app as real_app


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


def _day(day: int) -> datetime:
    """A fixed UTC timestamp in June 2026."""
    return datetime(2026, 6, day, 12, 0, tzinfo=UTC)


# --- person record -------------------------------------------------------------------------


def test_person_record_has_addresses_phones_profiles_company_and_owner(
    db_session: Session,
) -> None:
    """The view carries every child row, the company and the owner's address."""
    owner = _rep(db_session)
    company = make_company(db_session)
    person = make_person(db_session, company_id=company.id, owner_id=owner.id)
    make_person_email(
        db_session, person=person, normalized_address="b@x.example", address="b@x.example"
    )
    make_person_email(
        db_session,
        person=person,
        normalized_address="a@x.example",
        address="a@x.example",
        is_primary=True,
    )
    make_person_phone(db_session, person=person)
    make_social_profile(db_session, person=person)

    record = records.get_person_record(db_session, _rep(db_session), person.id)

    assert record.person.id == person.id
    assert record.company is not None and record.company.id == company.id
    assert record.owner_email == owner.email
    assert [email.normalized_address for email in record.emails] == ["a@x.example", "b@x.example"]
    assert len(record.phones) == 1
    assert len(record.social_profiles) == 1


def test_person_record_without_company_or_owner(db_session: Session) -> None:
    """A lead with no company and no owner shows both as missing."""
    person = make_person(db_session)

    record = records.get_person_record(db_session, _rep(db_session), person.id)

    assert record.company is None
    assert record.owner_email is None
    assert record.opted_out_addresses == []


def test_opted_out_addresses_list_only_own_active_opt_outs(db_session: Session) -> None:
    """The banner lists the lead's addresses with an active opt-out, not removed or foreign ones."""
    person = make_person(db_session)
    make_person_email(
        db_session, person=person, normalized_address="out@x.example", address="out@x.example"
    )
    make_person_email(
        db_session, person=person, normalized_address="back@x.example", address="back@x.example"
    )
    make_person_email(
        db_session, person=person, normalized_address="fine@x.example", address="fine@x.example"
    )
    make_opt_out(db_session, email_normalized="out@x.example")
    make_opt_out(
        db_session,
        email_normalized="back@x.example",
        removed_at=_day(1),
        removal_reason="agreed",
    )
    make_opt_out(db_session, email_normalized="stranger@y.example")

    record = records.get_person_record(db_session, _rep(db_session), person.id)

    assert record.opted_out_addresses == ["out@x.example"]


def test_person_record_of_an_unknown_lead_is_not_found(db_session: Session) -> None:
    """An id that does not exist raises PersonNotFoundError."""
    with pytest.raises(PersonNotFoundError):
        records.get_person_record(db_session, _rep(db_session), uuid.uuid4())


def test_a_disabled_user_is_refused(db_session: Session) -> None:
    """The service re-checks the permission: a disabled account cannot read a lead."""
    person = make_person(db_session)

    with pytest.raises(PermissionDeniedError):
        records.get_person_record(db_session, make_user(db_session, is_active=False), person.id)


# --- timeline ------------------------------------------------------------------------------


def test_timeline_is_newest_first_with_actor_and_pages(db_session: Session) -> None:
    """Events come newest first, with the actor's address when there is one."""
    person = make_person(db_session)
    actor = _rep(db_session)
    old = make_lead_event(db_session, person=person, occurred_at=_day(1), actor_id=actor.id)
    new = make_lead_event(db_session, person=person, occurred_at=_day(2), actor_id=None)
    make_lead_event(db_session, person=make_person(db_session))

    rows, total = records.list_timeline(db_session, _rep(db_session), person.id, limit=1, offset=0)
    rest, _ = records.list_timeline(db_session, _rep(db_session), person.id, limit=1, offset=1)

    assert [row.id for row in rows] == [new.id]
    assert rows[0].actor_email is None
    assert [row.id for row in rest] == [old.id]
    assert rest[0].actor_email == actor.email
    assert total == 2


def test_timeline_of_an_unknown_lead_is_not_found(db_session: Session) -> None:
    """An id that does not exist raises PersonNotFoundError."""
    with pytest.raises(PersonNotFoundError):
        records.list_timeline(db_session, _rep(db_session), uuid.uuid4(), limit=10, offset=0)


# --- company record ------------------------------------------------------------------------


def test_company_record_has_channels_and_the_people_count(db_session: Session) -> None:
    """The view carries the company, its generic channels and how many people it has."""
    company = make_company(db_session)
    make_contact_channel(db_session, company=company)
    make_person(db_session, company_id=company.id)
    make_person(db_session, company_id=company.id)
    make_person(db_session)

    record = records.get_company_record(db_session, _rep(db_session), company.id)

    assert record.company.id == company.id
    assert len(record.channels) == 1
    assert record.people_total == 2


def test_company_people_are_listed_by_name_with_owner(db_session: Session) -> None:
    """People of the company come by last then first name, with the owner's address."""
    company = make_company(db_session)
    owner = _rep(db_session)
    zed = make_person(
        db_session, company_id=company.id, first_name="Zed", last_name="Adams", owner_id=owner.id
    )
    amy = make_person(db_session, company_id=company.id, first_name="Amy", last_name="Zimmer")
    make_person(db_session, first_name="Other")

    rows, total = records.list_company_people(
        db_session, _rep(db_session), company.id, limit=50, offset=0
    )

    assert [row.id for row in rows] == [zed.id, amy.id]
    assert rows[0].owner_email == owner.email
    assert rows[1].owner_email is None
    assert total == 2


def test_unknown_company_is_not_found(db_session: Session) -> None:
    """An id that does not exist raises CompanyNotFoundError on both company reads."""
    rep = _rep(db_session)
    with pytest.raises(CompanyNotFoundError):
        records.get_company_record(db_session, rep, uuid.uuid4())
    with pytest.raises(CompanyNotFoundError):
        records.list_company_people(db_session, rep, uuid.uuid4(), limit=10, offset=0)


# --- routes --------------------------------------------------------------------------------


def test_anonymous_callers_are_refused(app: FastAPI, db_session: Session) -> None:
    """Without a session cookie every record route answers 401."""
    person = make_person(db_session)
    company = make_company(db_session)
    client = _client(db_session, app, None)

    for path in (
        f"/people/{person.id}",
        f"/people/{person.id}/timeline",
        f"/companies/{company.id}",
        f"/companies/{company.id}/people",
    ):
        assert client.get(path).status_code == 401


@pytest.mark.parametrize("role", list(UserRole))
def test_every_role_can_read_the_record_pages(
    app: FastAPI, db_session: Session, role: UserRole
) -> None:
    """Rep, manager and admin may read the lead, its timeline, the company and its people."""
    company = make_company(db_session)
    person = make_person(db_session, company_id=company.id)
    client = _client(db_session, app, role)

    assert client.get(f"/people/{person.id}").status_code == 200
    assert client.get(f"/people/{person.id}/timeline").status_code == 200
    assert client.get(f"/companies/{company.id}").status_code == 200
    assert client.get(f"/companies/{company.id}/people").status_code == 200


def test_person_route_shape(app: FastAPI, db_session: Session) -> None:
    """The lead answer carries the company link, addresses, banner list and raw facts."""
    company = make_company(db_session, name="Acme Rockets")
    person = make_person(db_session, company_id=company.id, replied_at=_day(3))
    make_person_email(
        db_session, person=person, normalized_address="out@x.example", address="Out@x.example"
    )
    make_opt_out(db_session, email_normalized="out@x.example")
    client = _client(db_session, app, UserRole.REP)

    body = client.get(f"/people/{person.id}").json()

    assert body["company"] == {
        "id": str(company.id),
        "name": "Acme Rockets",
        "domain": company.domain,
    }
    assert [email["address"] for email in body["emails"]] == ["Out@x.example"]
    assert body["opted_out_addresses"] == ["out@x.example"]
    assert body["replied_at"].startswith("2026-06-03")
    assert body["email_bounced"] is False


def test_timeline_and_company_routes_shape_and_fixed_messages(
    app: FastAPI, db_session: Session
) -> None:
    """The routes answer pages, and unknown ids answer fixed 404 messages."""
    company = make_company(db_session, employee_count=120)
    person = make_person(db_session, company_id=company.id)
    make_lead_event(db_session, person=person, event_type="note.added", detail={"note_id": "n"})
    client = _client(db_session, app, UserRole.REP)

    timeline = client.get(f"/people/{person.id}/timeline").json()
    company_body = client.get(f"/companies/{company.id}").json()
    people_body = client.get(f"/companies/{company.id}/people").json()
    missing_person = client.get(f"/people/{uuid.uuid4()}")
    missing_company = client.get(f"/companies/{uuid.uuid4()}")

    assert timeline["total"] == 1
    assert timeline["items"][0]["event_type"] == "note.added"
    assert timeline["items"][0]["detail"] == {"note_id": "n"}
    assert company_body["employee_count"] == 120
    assert company_body["people_total"] == 1
    assert [item["id"] for item in people_body["items"]] == [str(person.id)]
    assert (missing_person.status_code, missing_person.json()) == (
        404,
        {"detail": "Lead not found"},
    )
    assert (missing_company.status_code, missing_company.json()) == (
        404,
        {"detail": "Company not found"},
    )
