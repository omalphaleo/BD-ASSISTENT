"""Service for lead ownership: the Unassigned pool and assigning owners (M3-B3, D-075).

Needed because imports leave a lead without an owner when the source owner matches no user, and
a manager or admin must hand those leads out. This module lists the leads that have no owner
and assigns one owner to one or many leads in a single all-or-nothing step. Ownership is for
assignment and notifications, not a lock: every BD user still sees and works every lead (D-001).
Each assignment writes an `owner.assigned` timeline event per changed lead and one
`lead.owner_assigned` audit event for the call; both hold ids and counts only, never lead
data. Changes are committed here; the routes in people_api.py are thin wrappers. (The M2
import assignment in app.imports.assignment is a separate path for one import's unmatched
owners.)
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.core.models import User
from app.core.permissions import Permission, PermissionDeniedError, has_permission
from app.leads.flags import PersonNotFoundError
from app.leads.models import Company, LeadEvent, Person

AUDIT_OBJECT_TYPE = "person"
OWNER_ASSIGNED_EVENT = "owner.assigned"
# One request may assign at most this many leads, so a single call cannot lock the whole table.
MAX_BULK_ASSIGN = 500


class OwnerNotAssignableError(Exception):
    """The chosen owner does not exist or is not an active user."""


class OwnerConflictError(Exception):
    """One or more leads already have a different owner and reassignment was not confirmed."""


@dataclass(frozen=True, slots=True)
class UnassignedLead:
    """One lead without an owner, with just enough to recognise it."""

    id: uuid.UUID
    first_name: str
    last_name: str | None
    title: str | None
    company_name: str | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class AssignResult:
    """How many leads changed owner and how many already had that owner."""

    assigned: int
    unchanged: int


def _require(actor: User, permission: Permission) -> None:
    """Re-check the capability in the service so no other caller can skip it.

    Raises:
        PermissionDeniedError: If the actor's role does not grant it.
    """
    if not has_permission(actor, permission):
        raise PermissionDeniedError


def list_unassigned(
    db: Session,
    actor: User,
    *,
    search: str | None,
    limit: int,
    offset: int,
) -> tuple[list[UnassignedLead], int]:
    """List leads with no owner, newest first, optionally filtered by a text search (D-075).

    The search matches inside the first name, last name, job title and company name.

    Raises:
        PermissionDeniedError: If the actor lacks ASSIGN_LEADS (manager and admin only).
    """
    _require(actor, Permission.ASSIGN_LEADS)
    conditions = [Person.owner_id.is_(None)]
    needle = search.strip().lower() if search else ""
    if needle:
        pattern = f"%{needle}%"
        conditions.append(
            or_(
                Person.first_name.ilike(pattern),
                Person.last_name.ilike(pattern),
                Person.title.ilike(pattern),
                Company.name.ilike(pattern),
            )
        )
    rows = db.execute(
        select(
            Person.id,
            Person.first_name,
            Person.last_name,
            Person.title,
            Company.name,
            Person.created_at,
        )
        .outerjoin(Company, Company.id == Person.company_id)
        .where(*conditions)
        .order_by(Person.created_at.desc(), Person.id)
        .limit(limit)
        .offset(offset)
    ).all()
    total = (
        db.scalar(
            select(func.count())
            .select_from(Person)
            .outerjoin(Company, Company.id == Person.company_id)
            .where(*conditions)
        )
        or 0
    )
    return [UnassignedLead(*row) for row in rows], total


def assign_owner(
    db: Session,
    actor: User,
    person_ids: Sequence[uuid.UUID],
    owner_id: uuid.UUID,
    *,
    confirm_reassign: bool = False,
    ip_address: str | None = None,
) -> AssignResult:
    """Make one user the owner of the given leads, all or nothing (D-075).

    A lead that already has this owner is left alone (counted as unchanged); a lead that has a
    different owner requires `confirm_reassign=True` and is otherwise rejected with
    `OwnerConflictError`. Duplicate ids are ignored. The lead rows are locked in id order so two
    managers assigning overlapping leads cannot deadlock.

    Raises:
        PermissionDeniedError: If the actor lacks ASSIGN_LEADS.
        OwnerNotAssignableError: If the owner is not an active user.
        PersonNotFoundError: If any lead id does not exist (nothing is changed).
        OwnerConflictError: If any lead has a different owner and `confirm_reassign` is False.
    """
    _require(actor, Permission.ASSIGN_LEADS)
    owner = db.get(User, owner_id)
    if owner is None or not owner.is_active:
        raise OwnerNotAssignableError
    ids = sorted(set(person_ids))
    people = db.scalars(
        select(Person).where(Person.id.in_(ids)).order_by(Person.id).with_for_update()
    ).all()
    if len(people) != len(ids):
        raise PersonNotFoundError
    if not confirm_reassign and any(
        person.owner_id is not None and person.owner_id != owner_id for person in people
    ):
        raise OwnerConflictError
    changed: list[uuid.UUID] = []
    reassigned_count = 0
    for person in people:
        if person.owner_id == owner_id:
            continue
        if person.owner_id is not None:
            reassigned_count += 1
        db.add(
            LeadEvent(
                person_id=person.id,
                event_type=OWNER_ASSIGNED_EVENT,
                detail={
                    "owner_id": str(owner_id),
                    "previous_owner_id": str(person.owner_id) if person.owner_id else None,
                },
                actor_id=actor.id,
            )
        )
        person.owner_id = owner_id
        changed.append(person.id)
    if changed:
        record(
            db,
            action=AuditAction.LEAD_OWNER_ASSIGNED,
            actor_user_id=actor.id,
            object_type=AUDIT_OBJECT_TYPE,
            object_id=str(changed[0]) if len(ids) == 1 else None,
            summary={
                "owner_id": str(owner_id),
                "count": len(changed),
                "reassigned_count": reassigned_count,
                "confirm_reassign": confirm_reassign,
                "person_ids": [str(person_id) for person_id in changed],
            },
            ip_address=ip_address,
        )
    db.commit()
    return AssignResult(assigned=len(changed), unchanged=len(ids) - len(changed))
