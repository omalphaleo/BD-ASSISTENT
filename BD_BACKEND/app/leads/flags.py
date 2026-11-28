"""Service for the business status flags of a lead: set, clear and list (M3-B2, D-022, D-101).

Needed because BD marks leads as Qualified, Handed Off, existing customer, in conversation,
partner or competitor, and search and eligibility read those marks (Qualified and Handed Off
make a lead ineligible for campaigns; that rule lives in the eligibility service, not here).
Any BD user may set or clear a flag. Clearing deletes the row (only the latest state is kept,
D-008), so every change is also written to the lead timeline (LeadEvent) and the audit log
(D-101); those two hold the history. Each change is committed here; the routes in
people_api.py are thin wrappers. Audit summaries and timeline details hold the flag name and
ids only, never lead data.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.core.models import User
from app.core.permissions import Permission, PermissionDeniedError, has_permission
from app.leads.models import LeadEvent, LeadStatusFlag, LeadStatusFlagType, Person

AUDIT_OBJECT_TYPE = "person"
FLAG_SET_EVENT = "flag.set"
FLAG_CLEARED_EVENT = "flag.cleared"


class PersonNotFoundError(Exception):
    """The person id does not exist."""


class FlagAlreadySetError(Exception):
    """The flag is already set on this person."""


class FlagNotSetError(Exception):
    """The flag is not set on this person, so there is nothing to clear."""


def _require(actor: User, permission: Permission) -> None:
    """Re-check the capability in the service so no other caller can skip it.

    Raises:
        PermissionDeniedError: If the actor's role does not grant it.
    """
    if not has_permission(actor, permission):
        raise PermissionDeniedError


def _lock_person(db: Session, person_id: uuid.UUID) -> Person:
    """Load the person, locked so two changes to one lead's flags run one after the other.

    Raises:
        PersonNotFoundError: If the id does not exist.
    """
    person = db.get(Person, person_id, with_for_update=True)
    if person is None:
        raise PersonNotFoundError
    return person


def list_flags(db: Session, actor: User, person_id: uuid.UUID) -> list[LeadStatusFlag]:
    """Return the flags currently set on a person, oldest first.

    Raises:
        PermissionDeniedError: If the actor lacks VIEW_ALL_LEADS.
        PersonNotFoundError: If the person does not exist.
    """
    _require(actor, Permission.VIEW_ALL_LEADS)
    if db.get(Person, person_id) is None:
        raise PersonNotFoundError
    return list(
        db.scalars(
            select(LeadStatusFlag)
            .where(LeadStatusFlag.person_id == person_id)
            .order_by(LeadStatusFlag.set_at, LeadStatusFlag.flag_type)
        )
    )


def set_flag(
    db: Session,
    actor: User,
    person_id: uuid.UUID,
    flag_type: LeadStatusFlagType,
    *,
    ip_address: str | None = None,
) -> list[LeadStatusFlag]:
    """Set a flag on a person (D-101) and return all their flags.

    Raises:
        PermissionDeniedError: If the actor lacks SET_LEAD_STATUS_FLAG.
        PersonNotFoundError: If the person does not exist.
        FlagAlreadySetError: If the flag is already set.
    """
    _require(actor, Permission.SET_LEAD_STATUS_FLAG)
    _lock_person(db, person_id)
    db.add(LeadStatusFlag(person_id=person_id, flag_type=flag_type, set_by=actor.id))
    try:
        # The unique (person, flag) constraint is the final guard against a double set.
        db.flush()
    except IntegrityError as error:
        db.rollback()
        raise FlagAlreadySetError from error
    db.add(
        LeadEvent(
            person_id=person_id,
            event_type=FLAG_SET_EVENT,
            detail={"flag_type": flag_type.value},
            actor_id=actor.id,
        )
    )
    record(
        db,
        action=AuditAction.LEAD_FLAG_SET,
        actor_user_id=actor.id,
        object_type=AUDIT_OBJECT_TYPE,
        object_id=str(person_id),
        summary={"flag_type": flag_type.value},
        ip_address=ip_address,
    )
    db.commit()
    return list_flags(db, actor, person_id)


def clear_flag(
    db: Session,
    actor: User,
    person_id: uuid.UUID,
    flag_type: LeadStatusFlagType,
    *,
    ip_address: str | None = None,
) -> list[LeadStatusFlag]:
    """Clear a flag from a person (the row is deleted, D-008) and return the remaining flags.

    Raises:
        PermissionDeniedError: If the actor lacks SET_LEAD_STATUS_FLAG.
        PersonNotFoundError: If the person does not exist.
        FlagNotSetError: If the flag is not set.
    """
    _require(actor, Permission.SET_LEAD_STATUS_FLAG)
    _lock_person(db, person_id)
    flag = db.scalar(
        select(LeadStatusFlag).where(
            LeadStatusFlag.person_id == person_id, LeadStatusFlag.flag_type == flag_type
        )
    )
    if flag is None:
        raise FlagNotSetError
    db.delete(flag)
    db.add(
        LeadEvent(
            person_id=person_id,
            event_type=FLAG_CLEARED_EVENT,
            detail={"flag_type": flag_type.value},
            actor_id=actor.id,
        )
    )
    record(
        db,
        action=AuditAction.LEAD_FLAG_CLEARED,
        actor_user_id=actor.id,
        object_type=AUDIT_OBJECT_TYPE,
        object_id=str(person_id),
        summary={"flag_type": flag_type.value},
        ip_address=ip_address,
    )
    db.commit()
    return list_flags(db, actor, person_id)
