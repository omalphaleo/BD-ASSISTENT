"""Tests for lead notes, contact history and the same-account note (M3-B4, D-026, D-027).

Needed because reps rely on these before contacting someone: any user may add a note, every
note and every contact is visible to every rep, adding a note is audited without copying its
text, and the same-account note must name exactly the colleagues (not the viewer) who sent email
to someone at the same company. The API tests use the real app with the test's rolled-back
session. All data is synthetic.
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from csrf_client import CsrfTestClient
from factories.core import make_user
from factories.leads import make_company, make_lead_note, make_person, make_touch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.services import AuditAction
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.core.permissions import PermissionDeniedError
from app.db import get_session
from app.leads import history, notes
from app.leads.flags import PersonNotFoundError
from app.leads.models import LeadEvent, TouchDirection, TouchStatus
from app.leads.notes import NoteBodyError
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
    """A fixed UTC timestamp in June 2026, for ordering checks."""
    return datetime(2026, 6, day, 12, 0, tzinfo=UTC)


# --- notes: service ------------------------------------------------------------------------


def test_add_note_stores_the_trimmed_text_and_its_author(db_session: Session) -> None:
    """The note is trimmed, authored by the actor, and returned with the author's address."""
    rep = _rep(db_session)
    person = make_person(db_session)

    view = notes.add_note(db_session, rep, person.id, "  Called, call back in March.  ")

    assert view.body == "Called, call back in March."
    assert view.author_id == rep.id
    assert view.author_email == rep.email


@pytest.mark.parametrize("body", ["", "   ", "\n\t"])
def test_add_note_rejects_blank_text(db_session: Session, body: str) -> None:
    """A blank note raises NoteBodyError and stores nothing."""
    person = make_person(db_session)

    with pytest.raises(NoteBodyError):
        notes.add_note(db_session, _rep(db_session), person.id, body)

    assert notes.list_notes(db_session, _rep(db_session), person.id, limit=10, offset=0)[1] == 0


def test_add_note_to_an_unknown_lead_is_not_found(db_session: Session) -> None:
    """An id that does not exist raises PersonNotFoundError."""
    with pytest.raises(PersonNotFoundError):
        notes.add_note(db_session, _rep(db_session), uuid.uuid4(), "hello")


def test_a_disabled_user_cannot_add_a_note(db_session: Session) -> None:
    """The service re-checks the permission: a disabled account is refused."""
    person = make_person(db_session)
    disabled = make_user(db_session, is_active=False)

    with pytest.raises(PermissionDeniedError):
        notes.add_note(db_session, disabled, person.id, "hello")


def test_add_note_writes_a_timeline_event_and_an_audit_event_without_the_text(
    db_session: Session,
) -> None:
    """note.added and lead.note_added hold the note id only: the text can be personal data."""
    rep = _rep(db_session)
    person = make_person(db_session)

    view = notes.add_note(db_session, rep, person.id, "secret detail", ip_address="1.2.3.4")

    (event,) = db_session.scalars(select(LeadEvent).where(LeadEvent.person_id == person.id)).all()
    assert event.event_type == "note.added"
    assert event.detail == {"note_id": str(view.id)}
    (audit,) = db_session.scalars(
        select(AuditLog).where(AuditLog.action == AuditAction.LEAD_NOTE_ADDED)
    ).all()
    assert audit.actor_user_id == rep.id
    assert audit.object_id == str(person.id)
    assert audit.summary == {"note_id": str(view.id)}
    assert "secret detail" not in str(audit.summary) + str(event.detail)


def test_list_notes_is_newest_first_with_authors_and_pages(db_session: Session) -> None:
    """Every note of the lead shows, newest first, with its author; other leads' notes do not."""
    person = make_person(db_session)
    author = _rep(db_session)
    old = make_lead_note(db_session, person=person, author=author, created_at=_day(1))
    new = make_lead_note(db_session, person=person, author=author, created_at=_day(2))
    make_lead_note(db_session, person=make_person(db_session), author=author)

    rows, total = notes.list_notes(db_session, _rep(db_session), person.id, limit=1, offset=0)
    rest, _ = notes.list_notes(db_session, _rep(db_session), person.id, limit=1, offset=1)

    assert [row.id for row in rows] == [new.id]
    assert [row.id for row in rest] == [old.id]
    assert rows[0].author_email == author.email
    assert total == 2


def test_list_notes_of_an_unknown_lead_is_not_found(db_session: Session) -> None:
    """An id that does not exist raises PersonNotFoundError."""
    with pytest.raises(PersonNotFoundError):
        notes.list_notes(db_session, _rep(db_session), uuid.uuid4(), limit=10, offset=0)


# --- contact history -----------------------------------------------------------------------


def test_contact_history_lists_this_leads_touches_newest_first(db_session: Session) -> None:
    """Touches of other leads are left out; each entry names the rep who made the contact."""
    person = make_person(db_session)
    rep = _rep(db_session)
    first = make_touch(db_session, person=person, rep_id=rep.id, occurred_at=_day(1))
    second = make_touch(
        db_session,
        person=person,
        rep_id=rep.id,
        occurred_at=_day(2),
        direction=TouchDirection.INBOUND,
        status=TouchStatus.REPLIED,
    )
    make_touch(db_session, person=make_person(db_session), rep_id=rep.id)

    rows, total = history.list_contact_history(
        db_session, _rep(db_session), person.id, limit=50, offset=0
    )

    assert [row.id for row in rows] == [second.id, first.id]
    assert (rows[0].direction, rows[0].status, rows[0].channel) == ("inbound", "replied", "email")
    assert rows[0].rep_email == rep.email
    assert total == 2


def test_contact_history_keeps_a_touch_whose_rep_was_deleted(db_session: Session) -> None:
    """A touch with no rep still shows, with no address."""
    person = make_person(db_session)
    make_touch(db_session, person=person, rep_id=None)

    rows, _ = history.list_contact_history(
        db_session, _rep(db_session), person.id, limit=50, offset=0
    )

    assert rows[0].rep_id is None
    assert rows[0].rep_email is None


def test_contact_history_of_an_unknown_lead_is_not_found(db_session: Session) -> None:
    """An id that does not exist raises PersonNotFoundError."""
    with pytest.raises(PersonNotFoundError):
        history.list_contact_history(db_session, _rep(db_session), uuid.uuid4(), limit=5, offset=0)


# --- same-account note ---------------------------------------------------------------------


def test_same_account_names_colleagues_who_emailed_the_company(db_session: Session) -> None:
    """A colleague who emailed another person at the company is named with count and last date."""
    viewer, colleague = _rep(db_session), _rep(db_session)
    company = make_company(db_session)
    viewed = make_person(db_session, company_id=company.id)
    other_a = make_person(db_session, company_id=company.id)
    other_b = make_person(db_session, company_id=company.id)
    make_touch(db_session, person=other_a, rep_id=colleague.id, occurred_at=_day(1))
    make_touch(db_session, person=other_a, rep_id=colleague.id, occurred_at=_day(3))
    make_touch(db_session, person=other_b, rep_id=colleague.id, occurred_at=_day(2))

    note = history.same_account_note(db_session, viewer, viewed.id)

    assert note.company_id == company.id
    (named,) = note.colleagues
    assert named.user_id == colleague.id
    assert named.email == colleague.email
    assert named.people_contacted == 2
    assert named.last_contact_at == _day(3)


def test_same_account_ignores_the_viewer_inbound_mail_and_other_companies(
    db_session: Session,
) -> None:
    """Own contacts, inbound replies and other companies' contacts never create the note."""
    viewer, colleague = _rep(db_session), _rep(db_session)
    company = make_company(db_session)
    viewed = make_person(db_session, company_id=company.id)
    other = make_person(db_session, company_id=company.id)
    stranger = make_person(db_session, company_id=make_company(db_session).id)
    make_touch(db_session, person=other, rep_id=viewer.id)
    make_touch(db_session, person=other, rep_id=colleague.id, direction=TouchDirection.INBOUND)
    make_touch(db_session, person=stranger, rep_id=colleague.id)

    assert history.same_account_note(db_session, viewer, viewed.id).colleagues == []


def test_same_account_is_empty_without_a_company(db_session: Session) -> None:
    """A lead with no company has no account, so there is no note."""
    person = make_person(db_session)
    make_touch(db_session, person=person, rep_id=_rep(db_session).id)

    note = history.same_account_note(db_session, _rep(db_session), person.id)

    assert (note.company_id, note.colleagues) == (None, [])


def test_same_account_orders_colleagues_by_latest_contact(db_session: Session) -> None:
    """The colleague who contacted the company most recently is listed first."""
    viewer, early, late = _rep(db_session), _rep(db_session), _rep(db_session)
    company = make_company(db_session)
    viewed = make_person(db_session, company_id=company.id)
    other = make_person(db_session, company_id=company.id)
    make_touch(db_session, person=other, rep_id=early.id, occurred_at=_day(1))
    make_touch(db_session, person=other, rep_id=late.id, occurred_at=_day(5))

    note = history.same_account_note(db_session, viewer, viewed.id)

    assert [item.user_id for item in note.colleagues] == [late.id, early.id]


def test_same_account_of_an_unknown_lead_is_not_found(db_session: Session) -> None:
    """An id that does not exist raises PersonNotFoundError."""
    with pytest.raises(PersonNotFoundError):
        history.same_account_note(db_session, _rep(db_session), uuid.uuid4())


# --- routes --------------------------------------------------------------------------------


def test_anonymous_callers_are_refused(app: FastAPI, db_session: Session) -> None:
    """Without a session cookie: 401, or 403 from the CSRF check on a POST."""
    person = make_person(db_session)
    client = _client(db_session, app, None)

    for path in ("notes", "contact-history", "same-account"):
        assert client.get(f"/people/{person.id}/{path}").status_code == 401
    assert client.post(f"/people/{person.id}/notes", json={"body": "x"}).status_code in {401, 403}


@pytest.mark.parametrize("role", list(UserRole))
def test_every_role_can_add_and_read_notes(
    app: FastAPI, db_session: Session, role: UserRole
) -> None:
    """Rep, manager and admin may add a note (201) and read the list (200)."""
    person = make_person(db_session)
    client = _client(db_session, app, role)

    created = client.post(f"/people/{person.id}/notes", json={"body": " hello "})
    listed = client.get(f"/people/{person.id}/notes")

    assert created.status_code == 201
    assert created.json()["body"] == "hello"
    assert listed.status_code == 200
    assert [item["body"] for item in listed.json()["items"]] == ["hello"]
    assert listed.json()["total"] == 1


def test_note_routes_answer_fixed_messages(app: FastAPI, db_session: Session) -> None:
    """A blank note is 422, an unknown lead is 404 and an over-long note is 422."""
    person = make_person(db_session)
    client = _client(db_session, app, UserRole.REP)

    blank = client.post(f"/people/{person.id}/notes", json={"body": "   "})
    unknown = client.post(f"/people/{uuid.uuid4()}/notes", json={"body": "x"})
    too_long = client.post(f"/people/{person.id}/notes", json={"body": "x" * 5001})

    assert (blank.status_code, blank.json()) == (422, {"detail": "A note must not be empty."})
    assert (unknown.status_code, unknown.json()) == (404, {"detail": "Lead not found"})
    assert too_long.status_code == 422


def test_history_and_same_account_routes(app: FastAPI, db_session: Session) -> None:
    """The two read routes answer the history page and the same-account colleagues."""
    colleague = _rep(db_session)
    company = make_company(db_session)
    viewed = make_person(db_session, company_id=company.id)
    other = make_person(db_session, company_id=company.id)
    make_touch(db_session, person=other, rep_id=colleague.id, occurred_at=_day(4))
    make_touch(db_session, person=viewed, rep_id=colleague.id, occurred_at=_day(2))
    client = _client(db_session, app, UserRole.REP)

    history_body = client.get(f"/people/{viewed.id}/contact-history").json()
    account_body = client.get(f"/people/{viewed.id}/same-account").json()
    missing = client.get(f"/people/{uuid.uuid4()}/same-account")

    assert history_body["total"] == 1
    assert history_body["items"][0]["rep_email"] == colleague.email
    assert account_body["company_id"] == str(company.id)
    assert [item["user_id"] for item in account_body["colleagues"]] == [str(colleague.id)]
    assert account_body["colleagues"][0]["people_contacted"] == 2
    assert (missing.status_code, missing.json()) == (404, {"detail": "Lead not found"})
