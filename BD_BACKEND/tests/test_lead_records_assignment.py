"""Tests for lead assignment in app.leads.assignment and its /people routes (M3-B3, D-075).

Needed because assignment decides who owns each lead: only a manager or admin may assign, the
owner must be an active user, a bulk call must change all leads or none, every changed lead
gets a timeline event and the call gets one audit event holding ids and counts only, and the
Unassigned list must show exactly the leads without an owner. The API tests use the real app
with the test's rolled-back session. All data is synthetic.
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from csrf_client import CsrfTestClient
from factories.core import make_user
from factories.leads import make_company, make_person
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
from app.leads import assignment
from app.leads.assignment import OwnerNotAssignableError
from app.leads.flags import PersonNotFoundError
from app.leads.models import LeadEvent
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


def _manager(session: Session) -> User:
    """A synthetic manager."""
    return make_user(session, role=UserRole.MANAGER)


def _events(session: Session, person_id: uuid.UUID) -> list[LeadEvent]:
    """The timeline events of one person."""
    return list(session.scalars(select(LeadEvent).where(LeadEvent.person_id == person_id)))


# --- list_unassigned -----------------------------------------------------------------------


def test_unassigned_list_shows_only_leads_without_an_owner_newest_first(
    db_session: Session,
) -> None:
    """Owned leads are hidden; the rest come newest first with their company name."""
    owner = make_user(db_session)
    company = make_company(db_session, name="Acme Rockets")
    older = make_person(db_session, created_at=datetime(2026, 1, 1, tzinfo=UTC))
    newer = make_person(
        db_session, created_at=datetime(2026, 6, 1, tzinfo=UTC), company_id=company.id
    )
    make_person(db_session, owner_id=owner.id)

    rows, total = assignment.list_unassigned(
        db_session, _manager(db_session), search=None, limit=50, offset=0
    )

    assert [row.id for row in rows] == [newer.id, older.id]
    assert rows[0].company_name == "Acme Rockets"
    assert rows[1].company_name is None
    assert total == 2


def test_unassigned_search_matches_name_title_and_company(db_session: Session) -> None:
    """The text search looks inside first name, last name, job title and company name."""
    company = make_company(db_session, name="Zebra Works")
    by_company = make_person(db_session, company_id=company.id)
    by_title = make_person(db_session, title="Chief Wizard")
    make_person(db_session, first_name="Nobody")
    manager = _manager(db_session)

    def found(text: str) -> set[uuid.UUID]:
        rows, _ = assignment.list_unassigned(db_session, manager, search=text, limit=50, offset=0)
        return {row.id for row in rows}

    assert found("zebra") == {by_company.id}
    assert found(" WIZARD ") == {by_title.id}


def test_unassigned_list_pages_and_counts(db_session: Session) -> None:
    """limit and offset slice the list while total counts every match."""
    for _ in range(3):
        make_person(db_session)

    rows, total = assignment.list_unassigned(
        db_session, _manager(db_session), search=None, limit=2, offset=2
    )

    assert len(rows) == 1
    assert total == 3


def test_a_rep_cannot_list_or_assign(db_session: Session) -> None:
    """Only managers and admins may use assignment (ASSIGN_LEADS)."""
    rep = make_user(db_session)
    person = make_person(db_session)

    with pytest.raises(PermissionDeniedError):
        assignment.list_unassigned(db_session, rep, search=None, limit=10, offset=0)
    with pytest.raises(PermissionDeniedError):
        assignment.assign_owner(db_session, rep, [person.id], rep.id)

    assert person.owner_id is None


# --- assign_owner --------------------------------------------------------------------------


@pytest.mark.parametrize("role", [UserRole.MANAGER, UserRole.ADMIN])
def test_manager_and_admin_can_assign_one_lead(db_session: Session, role: UserRole) -> None:
    """A manager or admin makes a rep the owner; the answer counts one assignment."""
    actor = make_user(db_session, role=role)
    rep = make_user(db_session)
    person = make_person(db_session)

    result = assignment.assign_owner(db_session, actor, [person.id], rep.id)

    assert (result.assigned, result.unchanged) == (1, 0)
    assert person.owner_id == rep.id


def test_bulk_assign_changes_every_lead_and_ignores_duplicate_ids(db_session: Session) -> None:
    """Many leads get the owner in one call; a repeated id counts once."""
    manager = _manager(db_session)
    rep = make_user(db_session)
    people = [make_person(db_session) for _ in range(3)]
    ids = [person.id for person in people] + [people[0].id]

    result = assignment.assign_owner(db_session, manager, ids, rep.id)

    assert (result.assigned, result.unchanged) == (3, 0)
    assert {person.owner_id for person in people} == {rep.id}


def test_reassigning_moves_the_lead_and_an_unchanged_owner_is_counted(
    db_session: Session,
) -> None:
    """A lead with another owner is reassigned; one that already has this owner is unchanged."""
    manager = _manager(db_session)
    old_owner, new_owner = make_user(db_session), make_user(db_session)
    moved = make_person(db_session, owner_id=old_owner.id)
    same = make_person(db_session, owner_id=new_owner.id)

    # Moving a lead off another owner needs the explicit confirmation flag (D-075).
    result = assignment.assign_owner(
        db_session, manager, [moved.id, same.id], new_owner.id, confirm_reassign=True
    )

    assert (result.assigned, result.unchanged) == (1, 1)
    assert moved.owner_id == new_owner.id
    assert _events(db_session, same.id) == []


def test_assign_is_all_or_nothing_when_a_lead_is_missing(db_session: Session) -> None:
    """One unknown id raises PersonNotFoundError and no lead changes."""
    manager = _manager(db_session)
    rep = make_user(db_session)
    person = make_person(db_session)

    with pytest.raises(PersonNotFoundError):
        assignment.assign_owner(db_session, manager, [person.id, uuid.uuid4()], rep.id)

    assert person.owner_id is None
    assert _events(db_session, person.id) == []


def test_the_owner_must_be_an_active_user(db_session: Session) -> None:
    """A disabled or unknown owner raises OwnerNotAssignableError and nothing changes."""
    manager = _manager(db_session)
    disabled = make_user(db_session, is_active=False)
    person = make_person(db_session)

    with pytest.raises(OwnerNotAssignableError):
        assignment.assign_owner(db_session, manager, [person.id], disabled.id)
    with pytest.raises(OwnerNotAssignableError):
        assignment.assign_owner(db_session, manager, [person.id], uuid.uuid4())

    assert person.owner_id is None


def test_assign_writes_a_timeline_event_per_lead_and_one_audit_event(db_session: Session) -> None:
    """owner.assigned holds the owner and previous owner ids; the audit event holds ids only."""
    manager = _manager(db_session)
    old_owner, rep = make_user(db_session), make_user(db_session)
    fresh = make_person(db_session)
    moved = make_person(db_session, owner_id=old_owner.id)

    # `moved` has another owner, so the reassignment must be confirmed (D-075).
    assignment.assign_owner(
        db_session,
        manager,
        [fresh.id, moved.id],
        rep.id,
        confirm_reassign=True,
        ip_address="1.2.3.4",
    )

    (fresh_event,) = _events(db_session, fresh.id)
    assert fresh_event.event_type == "owner.assigned"
    assert fresh_event.detail == {"owner_id": str(rep.id), "previous_owner_id": None}
    assert fresh_event.actor_id == manager.id
    (moved_event,) = _events(db_session, moved.id)
    assert moved_event.detail == {"owner_id": str(rep.id), "previous_owner_id": str(old_owner.id)}
    (audit,) = db_session.scalars(
        select(AuditLog).where(AuditLog.action == AuditAction.LEAD_OWNER_ASSIGNED)
    ).all()
    assert audit.actor_user_id == manager.id
    assert audit.object_id is None
    assert audit.summary["count"] == 2
    assert set(audit.summary["person_ids"]) == {str(fresh.id), str(moved.id)}
    assert audit.ip_address == "1.2.3.4"


def test_a_single_assignment_audit_event_names_the_lead(db_session: Session) -> None:
    """For one lead the audit object is that lead."""
    person = make_person(db_session)

    assignment.assign_owner(db_session, _manager(db_session), [person.id], make_user(db_session).id)

    (audit,) = db_session.scalars(
        select(AuditLog).where(AuditLog.action == AuditAction.LEAD_OWNER_ASSIGNED)
    ).all()
    assert audit.object_id == str(person.id)


def test_nothing_changed_writes_no_audit_event(db_session: Session) -> None:
    """Assigning the owner a lead already has changes nothing and is not audited."""
    rep = make_user(db_session)
    person = make_person(db_session, owner_id=rep.id)

    result = assignment.assign_owner(db_session, _manager(db_session), [person.id], rep.id)

    assert (result.assigned, result.unchanged) == (0, 1)
    assert not db_session.scalars(
        select(AuditLog).where(AuditLog.action == AuditAction.LEAD_OWNER_ASSIGNED)
    ).all()


# --- routes --------------------------------------------------------------------------------


def test_anonymous_callers_are_refused(app: FastAPI, db_session: Session) -> None:
    """Without a session cookie: 401, or 403 from the CSRF check on a POST."""
    client = _client(db_session, app, None)

    assert client.get("/people/unassigned").status_code == 401
    body = {"owner_id": str(uuid.uuid4())}
    assert client.post(f"/people/{uuid.uuid4()}/owner", json=body).status_code in {401, 403}


def test_a_rep_gets_403_on_every_assignment_route(app: FastAPI, db_session: Session) -> None:
    """The server refuses a rep on the list, the single and the bulk assignment."""
    client = _client(db_session, app, UserRole.REP)
    person = make_person(db_session)
    owner = str(uuid.uuid4())

    assert client.get("/people/unassigned").status_code == 403
    assert client.post(f"/people/{person.id}/owner", json={"owner_id": owner}).status_code == 403
    bulk = client.post("/people/owner", json={"person_ids": [str(person.id)], "owner_id": owner})
    assert bulk.status_code == 403


def test_manager_lists_and_assigns_through_the_routes(app: FastAPI, db_session: Session) -> None:
    """A manager sees the pool, assigns one lead, then bulk assigns; the pool shrinks."""
    rep = make_user(db_session)
    first, second, third = (make_person(db_session) for _ in range(3))
    client = _client(db_session, app, UserRole.MANAGER)

    listed = client.get("/people/unassigned").json()
    assert listed["total"] == 3
    assert {"id", "first_name", "last_name", "title", "company_name", "created_at"} <= set(
        listed["items"][0]
    )

    single = client.post(f"/people/{first.id}/owner", json={"owner_id": str(rep.id)})
    assert (single.status_code, single.json()) == (200, {"assigned": 1, "unchanged": 0})
    bulk = client.post(
        "/people/owner",
        json={
            "person_ids": [str(second.id), str(third.id), str(first.id)],
            "owner_id": str(rep.id),
        },
    )
    assert (bulk.status_code, bulk.json()) == (200, {"assigned": 2, "unchanged": 1})
    assert client.get("/people/unassigned").json()["total"] == 0


def test_assignment_routes_answer_fixed_messages(app: FastAPI, db_session: Session) -> None:
    """Unknown lead is 404, a disabled owner is 422 and an oversized or empty bulk is 422."""
    person = make_person(db_session)
    disabled = make_user(db_session, is_active=False)
    rep = make_user(db_session)
    client = _client(db_session, app, UserRole.ADMIN)

    single_missing = client.post(f"/people/{uuid.uuid4()}/owner", json={"owner_id": str(rep.id)})
    bulk_missing = client.post(
        "/people/owner", json={"person_ids": [str(uuid.uuid4())], "owner_id": str(rep.id)}
    )
    bad_owner = client.post(f"/people/{person.id}/owner", json={"owner_id": str(disabled.id)})
    empty = client.post("/people/owner", json={"person_ids": [], "owner_id": str(rep.id)})
    too_many = client.post(
        "/people/owner",
        json={"person_ids": [str(uuid.uuid4()) for _ in range(501)], "owner_id": str(rep.id)},
    )

    assert single_missing.status_code == 404
    assert single_missing.json() == {"detail": "Lead not found"}
    assert (bulk_missing.status_code, bulk_missing.json()) == (
        404,
        {"detail": "One or more leads were not found."},
    )
    assert (bad_owner.status_code, bad_owner.json()) == (
        422,
        {"detail": "Choose an active user to assign the leads to."},
    )
    assert empty.status_code == 422
    assert too_many.status_code == 422
