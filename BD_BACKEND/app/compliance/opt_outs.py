"""Service for the opt-out list: add, soft-remove, list and search (M3-B1, D-066, D-067).

Needed because an opt-out is the only suppression the app enforces with no override: an address
on the list is never contacted. Any BD user may add an address; only a manager or admin may
remove one, and must say why. A removal is soft (the row stays with who, when and why), and the
partial unique index lets the same address opt out again later as a new row. Rows are keyed by
the normalized address, never linked to a person, so they survive erase-person (D-099).
Every change is audited and committed here; the routes in opt_outs_api.py are thin wrappers.

Audit summaries hold ids and flags only: the address and the free-text reason can identify a
person, so they are never copied into the permanent audit log. compliance must not import
from leads (leads already imports compliance), so the address is cleaned with the core
helper and checked with a small local pattern.
"""

import re
import uuid
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.compliance.models import OptOut, OptOutSource
from app.core.clock import now
from app.core.models import User
from app.core.permissions import Permission, PermissionDeniedError, has_permission
from app.core.services import normalize_email

AUDIT_OBJECT_TYPE = "opt_out"
MAX_EMAIL_LENGTH = 320  # matches the opt_outs.email_normalized column
_EMAIL_SHAPE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s.]+$")


class OptOutStatus(StrEnum):
    """Which opt-outs a list shows: still in force, removed, or both."""

    ACTIVE = "active"
    REMOVED = "removed"
    ALL = "all"


class OptOutNotFoundError(Exception):
    """The opt-out id does not exist."""


class OptOutExistsError(Exception):
    """The address already has an active opt-out."""


class OptOutAlreadyRemovedError(Exception):
    """The opt-out was removed earlier."""


class OptOutEmailError(Exception):
    """The address is blank, too long or not shaped like an email."""


class OptOutReasonError(Exception):
    """A reason is required (removal) but blank after trimming."""


def _clean(value: str | None) -> str | None:
    """Trim a free-text value; None for missing or blank."""
    if value is None:
        return None
    return value.strip() or None


def _normalized_address(raw: str) -> str:
    """Return the lowercase trimmed address.

    Raises:
        OptOutEmailError: If it is blank, longer than the column or not shaped like an email.
    """
    address = normalize_email(raw)
    if len(address) > MAX_EMAIL_LENGTH or _EMAIL_SHAPE.match(address) is None:
        raise OptOutEmailError
    return address


def _require(actor: User, permission: Permission) -> None:
    """Re-check the capability in the service so no other caller can skip it.

    Raises:
        PermissionDeniedError: If the actor's role does not grant it.
    """
    if not has_permission(actor, permission):
        raise PermissionDeniedError


def add_opt_out(
    db: Session,
    actor: User,
    *,
    email: str,
    reason: str | None,
    ip_address: str | None = None,
) -> OptOut:
    """Add a manual opt-out for an address (D-066); any BD user may do it.

    The reason is optional here (an imported list may not carry one); removal requires one.

    Raises:
        PermissionDeniedError: If the actor lacks ADD_OPT_OUT.
        OptOutEmailError: If the address is not a valid email.
        OptOutExistsError: If the address already has an active opt-out.
    """
    _require(actor, Permission.ADD_OPT_OUT)
    address = _normalized_address(email)
    opt_out = OptOut(
        email_normalized=address,
        source=OptOutSource.MANUAL,
        reason=_clean(reason),
        created_by=actor.id,
    )
    db.add(opt_out)
    try:
        # The partial unique index is the guard against two active rows, even in a race.
        db.flush()
    except IntegrityError as error:
        db.rollback()
        raise OptOutExistsError from error
    record(
        db,
        action=AuditAction.OPT_OUT_ADDED,
        actor_user_id=actor.id,
        object_type=AUDIT_OBJECT_TYPE,
        object_id=str(opt_out.id),
        summary={"source": opt_out.source.value, "reason_given": opt_out.reason is not None},
        ip_address=ip_address,
    )
    db.commit()
    return opt_out


def remove_opt_out(
    db: Session,
    actor: User,
    opt_out_id: uuid.UUID,
    *,
    reason: str,
    ip_address: str | None = None,
) -> OptOut:
    """Soft-remove an opt-out: keep the row and record when, by whom and why (D-066).

    Raises:
        PermissionDeniedError: If the actor lacks REMOVE_OPT_OUT (manager and admin only).
        OptOutReasonError: If the reason is blank.
        OptOutNotFoundError: If the id does not exist.
        OptOutAlreadyRemovedError: If it was removed earlier.
    """
    _require(actor, Permission.REMOVE_OPT_OUT)
    cleaned_reason = _clean(reason)
    if cleaned_reason is None:
        raise OptOutReasonError
    # Locked so two managers removing at once cannot both succeed.
    opt_out = db.get(OptOut, opt_out_id, with_for_update=True)
    if opt_out is None:
        raise OptOutNotFoundError
    if opt_out.removed_at is not None:
        raise OptOutAlreadyRemovedError
    opt_out.removed_at = now()
    opt_out.removed_by = actor.id
    opt_out.removal_reason = cleaned_reason
    db.flush()
    record(
        db,
        action=AuditAction.OPT_OUT_REMOVED,
        actor_user_id=actor.id,
        object_type=AUDIT_OBJECT_TYPE,
        object_id=str(opt_out.id),
        summary={"source": opt_out.source.value, "reason_given": True},
        ip_address=ip_address,
    )
    db.commit()
    return opt_out


def _day_start(day: date) -> datetime:
    """Midnight UTC at the start of a calendar day."""
    return datetime.combine(day, time.min, tzinfo=UTC)


def list_opt_outs(
    db: Session,
    actor: User,
    *,
    search: str | None = None,
    reason: str | None = None,
    source: OptOutSource | None = None,
    status: OptOutStatus = OptOutStatus.ACTIVE,
    created_from: date | None = None,
    created_to: date | None = None,
    limit: int,
    offset: int,
) -> tuple[list[OptOut], int]:
    """List opt-outs, newest first, filtered by address, reason, source, status and date (D-067).

    `created_to` is inclusive: the whole of that day is included.

    Raises:
        PermissionDeniedError: If the actor lacks VIEW_OPT_OUTS.
    """
    _require(actor, Permission.VIEW_OPT_OUTS)
    conditions = []
    needle = _clean(search)
    if needle is not None:
        conditions.append(OptOut.email_normalized.ilike(f"%{needle.lower()}%"))
    reason_needle = _clean(reason)
    if reason_needle is not None:
        conditions.append(OptOut.reason.ilike(f"%{reason_needle}%"))
    if source is not None:
        conditions.append(OptOut.source == source)
    if status is OptOutStatus.ACTIVE:
        conditions.append(OptOut.removed_at.is_(None))
    elif status is OptOutStatus.REMOVED:
        conditions.append(OptOut.removed_at.is_not(None))
    if created_from is not None:
        conditions.append(OptOut.created_at >= _day_start(created_from))
    if created_to is not None:
        conditions.append(OptOut.created_at < _day_start(created_to + timedelta(days=1)))
    rows = db.scalars(
        select(OptOut)
        .where(*conditions)
        .order_by(OptOut.created_at.desc(), OptOut.id)
        .limit(limit)
        .offset(offset)
    ).all()
    total = db.scalar(select(func.count()).select_from(OptOut).where(*conditions)) or 0
    return list(rows), total
