"""Tests for erase-person in app.compliance.erasure and POST /people/{id}/erase (M3-B6, D-099).

Needed because erasing someone is a compliance duty with two halves that must both hold: nothing
personal may remain anywhere (the scan below looks at every text column of every table), and the
person's addresses must stay opted out so they are never contacted again. Also covered: only an
admin may erase, the reason is required, the record and audit event hold counts only, a failure
changes nothing, and every table that references people either cascades or is erased explicitly.
The API tests use the real app with the test's rolled-back session. All data is synthetic.
"""

import uuid
from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import make_campaign_lead
from factories.compliance import make_opt_out
from factories.core import make_user
from factories.imports import make_raw_row
from factories.leads import (
    make_lead_event,
    make_lead_note,
    make_lead_status_flag,
    make_person,
    make_person_email,
    make_person_phone,
    make_quarantine_record,
    make_social_profile,
    make_touch,
)
from factories.mail import make_inbound_message, make_mail_thread
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import ARRAY, JSON, String, Text, cast, func, select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.services import AuditAction
from app.compliance import erasure
from app.compliance.erasure import ErasePersonNotFoundError, ErasureReasonError
from app.compliance.models import ErasureRecord, OptOut
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.core.permissions import PermissionDeniedError
from app.db import Base, get_session
from app.imports.models import RawRow
from app.leads.models import Person, QuarantineRecord
from app.main import app as real_app

ADDRESS = "q.contact@erasetest.example"
NAME = "Zorblat"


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


def _admin(session: Session) -> User:
    """A synthetic admin."""
    return make_user(session, role=UserRole.ADMIN)


def _rich_person(session: Session) -> Person:
    """A person with data in every kind of table, using a unique name and address."""
    person = make_person(session, first_name=NAME, last_name="Quux")
    make_person_email(session, person=person, address=ADDRESS.upper(), normalized_address=ADDRESS)
    make_person_email(
        session,
        person=person,
        address="q.second@erasetest.example",
        normalized_address="q.second@erasetest.example",
    )
    make_person_phone(session, person=person)
    make_social_profile(session, person=person)
    make_lead_note(session, person=person)
    make_lead_event(session, person=person)
    make_lead_status_flag(session, person=person)
    make_touch(session, person=person)
    return person


def _exists(session: Session, model: type[Base], row_id: uuid.UUID) -> bool:
    """Whether the row is in the database (a query, because the database cascade deletes rows
    behind the session's back and a cached object would then fail to refresh)."""
    count = session.scalar(
        select(func.count()).select_from(model).where(model.id == row_id)  # type: ignore[attr-defined]
    )
    return bool(count)


def _text_hits(session: Session, needle: str) -> list[str]:
    """Names of the "table.column" places where the text still appears (case-insensitive)."""
    hits: list[str] = []
    for table in Base.metadata.sorted_tables:
        for column in table.columns:
            if not isinstance(column.type, String | Text | JSON | ARRAY):
                continue
            found = session.scalar(
                select(func.count())
                .select_from(table)
                .where(cast(column, Text).ilike(f"%{needle}%"))
            )
            if found:
                hits.append(f"{table.name}.{column.name}")
    return hits


# --- the erase -----------------------------------------------------------------------------


def test_erase_removes_the_person_and_everything_that_belongs_to_them(
    db_session: Session,
) -> None:
    """The person and every child row are gone; other people are untouched."""
    person = _rich_person(db_session)
    other = make_person(db_session)
    make_lead_note(db_session, person=other)

    erasure.erase_person(db_session, _admin(db_session), person.id, reason="Request received")

    assert db_session.get(Person, person.id) is None
    assert db_session.get(Person, other.id) is not None
    for table in Base.metadata.sorted_tables:
        for column in table.columns:
            if any(fk.column.table.name == "people" for fk in column.foreign_keys):
                left = db_session.scalar(
                    select(func.count()).select_from(table).where(column == person.id)
                )
                assert left == 0, f"{table.name}.{column.name} still references the person"


def test_nothing_personal_remains_in_any_table_but_the_opt_out(db_session: Session) -> None:
    """A scan of every text column finds the name nowhere and the address only in opt_outs."""
    person = _rich_person(db_session)
    raw = make_raw_row(
        db_session, person_id=person.id, email_normalized=ADDRESS, original_values={"First": NAME}
    )
    make_quarantine_record(db_session, raw_row_id=raw.id, payload={"first_name": NAME})

    erasure.erase_person(db_session, _admin(db_session), person.id, reason="Request received")

    assert _text_hits(db_session, NAME) == []
    assert _text_hits(db_session, "erasetest.example") == ["opt_outs.email_normalized"]


def test_original_rows_linked_or_unlinked_are_deleted_with_their_quarantine_records(
    db_session: Session,
) -> None:
    """Rows linked to the person and unlinked rows with their address go; others stay."""
    person = _rich_person(db_session)
    linked = make_raw_row(db_session, person_id=person.id, email_normalized=ADDRESS)
    unlinked = make_raw_row(db_session, person_id=None, email_normalized=ADDRESS)
    quarantined = make_quarantine_record(db_session, raw_row_id=unlinked.id)
    unrelated = make_raw_row(db_session, email_normalized="someone.else@other.example")
    # Read the ids first: the erase deletes these rows behind the session's back.
    ids = {
        "linked": linked.id,
        "unlinked": unlinked.id,
        "quarantined": quarantined.id,
        "unrelated": unrelated.id,
    }

    erasure.erase_person(db_session, _admin(db_session), person.id, reason="Request received")

    assert not _exists(db_session, RawRow, ids["linked"])
    assert not _exists(db_session, RawRow, ids["unlinked"])
    assert not _exists(db_session, QuarantineRecord, ids["quarantined"])
    assert _exists(db_session, RawRow, ids["unrelated"])


# --- the addresses stay opted out ----------------------------------------------------------


def test_every_address_is_opted_out_afterwards(db_session: Session) -> None:
    """An active opt-out exists for each address, whether or not one existed before."""
    person = _rich_person(db_session)
    make_opt_out(db_session, email_normalized=ADDRESS)
    admin = _admin(db_session)

    _, created = erasure.erase_person(db_session, admin, person.id, reason="Request received")

    active = set(
        db_session.scalars(
            select(OptOut.email_normalized).where(
                OptOut.email_normalized.like("%erasetest.example"), OptOut.removed_at.is_(None)
            )
        )
    )
    assert active == {ADDRESS, "q.second@erasetest.example"}
    assert created == 1  # the first address already had one; only the second was added


def test_a_removed_opt_out_is_replaced_by_a_new_active_one(db_session: Session) -> None:
    """An address whose opt-out was removed gets a new active opt-out; the old row stays."""
    from datetime import UTC, datetime

    person = _rich_person(db_session)
    old = make_opt_out(
        db_session,
        email_normalized=ADDRESS,
        removed_at=datetime(2026, 1, 1, tzinfo=UTC),
        removal_reason="agreed",
    )

    erasure.erase_person(db_session, _admin(db_session), person.id, reason="Request received")

    rows = db_session.scalars(select(OptOut).where(OptOut.email_normalized == ADDRESS)).all()
    assert len(rows) == 2
    assert old.removed_at is not None
    assert sum(row.removed_at is None for row in rows) == 1


# --- the record and the audit event --------------------------------------------------------


def test_the_erasure_record_holds_counts_including_indirect_rows(db_session: Session) -> None:
    """Counts cover direct children and rows reached through them, and name no person data."""
    person = _rich_person(db_session)
    thread = make_mail_thread(db_session, person=person)
    make_inbound_message(db_session, thread=thread)
    make_campaign_lead(db_session, person=person)
    admin = _admin(db_session)

    record, _ = erasure.erase_person(db_session, admin, person.id, reason=" Request received ")

    assert record.former_person_id == person.id
    assert record.erased_by == admin.id
    assert record.reason == "Request received"
    counts = record.removed_counts
    assert counts["people"] == 1
    assert counts["person_emails"] == 2
    assert counts["lead_notes"] == 1
    assert counts["touches"] == 1
    assert counts["mail_threads"] == 1
    assert counts["inbound_messages"] == 1  # reached through the thread, not the person
    assert counts["campaign_leads"] == 1
    assert NAME.lower() not in str(counts).lower()
    assert db_session.get(ErasureRecord, record.id) is not None


def test_the_audit_event_holds_counts_and_ids_only(db_session: Session) -> None:
    """person.erased records the counts and the opt-outs added, never the reason or the address."""
    person = _rich_person(db_session)
    admin = _admin(db_session)

    erasure.erase_person(
        db_session, admin, person.id, reason="Mr Zorblat asked by phone", ip_address="1.2.3.4"
    )

    (audit,) = db_session.scalars(
        select(AuditLog).where(AuditLog.action == AuditAction.PERSON_ERASED)
    ).all()
    assert audit.actor_user_id == admin.id
    assert audit.object_id == str(person.id)
    assert audit.summary["opt_outs_added"] == 2
    assert audit.summary["removed_counts"]["people"] == 1
    assert audit.ip_address == "1.2.3.4"
    assert "asked by phone" not in str(audit.summary)
    assert ADDRESS not in str(audit.summary)


# --- refusals change nothing ---------------------------------------------------------------


@pytest.mark.parametrize("role", [UserRole.REP, UserRole.MANAGER])
def test_only_an_admin_may_erase(db_session: Session, role: UserRole) -> None:
    """A rep or manager gets PermissionDeniedError and the person stays."""
    person = _rich_person(db_session)

    with pytest.raises(PermissionDeniedError):
        erasure.erase_person(
            db_session, make_user(db_session, role=role), person.id, reason="Request received"
        )

    assert db_session.get(Person, person.id) is not None


@pytest.mark.parametrize("reason", ["", "   "])
def test_a_reason_is_required(db_session: Session, reason: str) -> None:
    """A blank reason raises ErasureReasonError and nothing is erased or opted out."""
    person = _rich_person(db_session)

    with pytest.raises(ErasureReasonError):
        erasure.erase_person(db_session, _admin(db_session), person.id, reason=reason)

    assert db_session.get(Person, person.id) is not None
    assert db_session.scalar(select(func.count()).select_from(ErasureRecord)) == 0


def test_an_unknown_person_is_not_found(db_session: Session) -> None:
    """An id that does not exist raises ErasePersonNotFoundError."""
    with pytest.raises(ErasePersonNotFoundError):
        erasure.erase_person(db_session, _admin(db_session), uuid.uuid4(), reason="Request")


# --- every table that references people is handled -----------------------------------------


def test_every_foreign_key_to_people_cascades_or_is_erased_explicitly() -> None:
    """A new table referencing people with RESTRICT or SET NULL fails here, so it is not missed."""
    explicitly_erased = {"raw_rows"}  # SET NULL on purpose; erase_person deletes these rows itself
    offenders = []
    for table in Base.metadata.sorted_tables:
        for column in table.columns:
            for foreign_key in column.foreign_keys:
                if foreign_key.column.table.name != "people":
                    continue
                cascades = (foreign_key.ondelete or "").upper() == "CASCADE"
                if not cascades and table.name not in explicitly_erased:
                    offenders.append(f"{table.name}.{column.name}")
    assert offenders == []


# --- the route -----------------------------------------------------------------------------


def test_route_access_is_admin_only(app: FastAPI, db_session: Session) -> None:
    """Anonymous callers are refused; a rep and a manager get 403 and nothing is erased."""
    person = _rich_person(db_session)
    body = {"reason": "Request received"}

    anonymous = _client(db_session, app, None).post(f"/people/{person.id}/erase", json=body)
    rep = _client(db_session, app, UserRole.REP).post(f"/people/{person.id}/erase", json=body)
    manager = _client(db_session, app, UserRole.MANAGER).post(
        f"/people/{person.id}/erase", json=body
    )

    assert anonymous.status_code in {401, 403}
    assert (rep.status_code, manager.status_code) == (403, 403)
    assert db_session.get(Person, person.id) is not None


def test_route_erases_and_answers_counts_only(app: FastAPI, db_session: Session) -> None:
    """An admin erases; the answer holds the record id, counts and opt-outs added."""
    person = _rich_person(db_session)
    client = _client(db_session, app, UserRole.ADMIN)

    response = client.post(f"/people/{person.id}/erase", json={"reason": "Request received"})

    assert response.status_code == 200
    body = response.json()
    assert body["former_person_id"] == str(person.id)
    assert body["removed_counts"]["people"] == 1
    assert body["opt_outs_added"] == 2
    assert NAME not in response.text
    assert client.get(f"/people/{person.id}").status_code == 404


def test_route_answers_fixed_messages(app: FastAPI, db_session: Session) -> None:
    """A blank reason is 422 and an unknown lead is 404, with fixed messages."""
    person = _rich_person(db_session)
    client = _client(db_session, app, UserRole.ADMIN)

    blank = client.post(f"/people/{person.id}/erase", json={"reason": "   "})
    unknown = client.post(f"/people/{uuid.uuid4()}/erase", json={"reason": "x"})

    assert (blank.status_code, blank.json()) == (422, {"detail": "A reason is required."})
    assert (unknown.status_code, unknown.json()) == (404, {"detail": "Lead not found"})
    assert db_session.get(Person, person.id) is not None
