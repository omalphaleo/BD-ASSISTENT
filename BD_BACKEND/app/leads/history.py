"""Contact history of a lead and the same-account note (M3-B4, D-026, D-027).

Needed so every rep can see who contacted a lead, when and with what result before reaching
out (D-026), and is told when a colleague is already engaging the same company (D-027): reps may
contact different people at one company, but should know about it. History is read from the
`touches` table; this module never writes. "Same account" means the same `company_id` (a person
with no company has none). Reading is open to every BD user (D-001).
"""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import distinct, func, select
from sqlalchemy.orm import Session

from app.core.models import User
from app.core.permissions import Permission, PermissionDeniedError, has_permission
from app.leads.flags import PersonNotFoundError
from app.leads.models import Person, Touch, TouchDirection


@dataclass(frozen=True, slots=True)
class ContactEntry:
    """One contact with a lead: channel, direction, outcome, when and by whom."""

    id: uuid.UUID
    channel: str
    direction: str
    status: str
    occurred_at: datetime
    rep_id: uuid.UUID | None
    rep_email: str | None
    campaign_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class Colleague:
    """A colleague who has contacted people at the company."""

    user_id: uuid.UUID
    email: str
    last_contact_at: datetime
    people_contacted: int


@dataclass(frozen=True, slots=True)
class SameAccountNote:
    """Colleagues already engaging the lead's company; an empty list means no note."""

    company_id: uuid.UUID | None
    colleagues: list[Colleague]


def _require_view(actor: User) -> None:
    """Re-check VIEW_ALL_LEADS in the service so no other caller can skip it.

    Raises:
        PermissionDeniedError: If the actor's role does not grant it.
    """
    if not has_permission(actor, Permission.VIEW_ALL_LEADS):
        raise PermissionDeniedError


def list_contact_history(
    db: Session, actor: User, person_id: uuid.UUID, *, limit: int, offset: int
) -> tuple[list[ContactEntry], int]:
    """List the contacts with a lead, newest first, visible to every rep (D-026).

    Raises:
        PermissionDeniedError: If the actor lacks VIEW_ALL_LEADS.
        PersonNotFoundError: If the lead does not exist.
    """
    _require_view(actor)
    if db.get(Person, person_id) is None:
        raise PersonNotFoundError
    rows = db.execute(
        select(
            Touch.id,
            Touch.channel,
            Touch.direction,
            Touch.status,
            Touch.occurred_at,
            Touch.rep_id,
            User.email,
            Touch.campaign_id,
        )
        .outerjoin(User, User.id == Touch.rep_id)
        .where(Touch.person_id == person_id)
        .order_by(Touch.occurred_at.desc(), Touch.id)
        .limit(limit)
        .offset(offset)
    ).all()
    total = (
        db.scalar(select(func.count()).select_from(Touch).where(Touch.person_id == person_id)) or 0
    )
    entries = [
        ContactEntry(id, channel.value, direction.value, status.value, *rest)
        for id, channel, direction, status, *rest in rows
    ]
    return entries, total


def same_account_note(db: Session, actor: User, person_id: uuid.UUID) -> SameAccountNote:
    """Find the colleagues who sent email to anyone at this lead's company (D-027).

    Only outbound contacts by users other than the actor count; the lead itself is included, so
    a colleague who already wrote to this very person is named too. The list is empty when the
    lead has no company or no colleague has engaged it.

    Raises:
        PermissionDeniedError: If the actor lacks VIEW_ALL_LEADS.
        PersonNotFoundError: If the lead does not exist.
    """
    _require_view(actor)
    person = db.get(Person, person_id)
    if person is None:
        raise PersonNotFoundError
    if person.company_id is None:
        return SameAccountNote(company_id=None, colleagues=[])
    last_contact = func.max(Touch.occurred_at)
    rows = db.execute(
        select(User.id, User.email, last_contact, func.count(distinct(Touch.person_id)))
        .join(Touch, Touch.rep_id == User.id)
        .join(Person, Person.id == Touch.person_id)
        .where(
            Person.company_id == person.company_id,
            Touch.direction == TouchDirection.OUTBOUND,
            User.id != actor.id,
        )
        .group_by(User.id, User.email)
        .order_by(last_contact.desc(), User.email)
    ).all()
    return SameAccountNote(
        company_id=person.company_id, colleagues=[Colleague(*row) for row in rows]
    )
