"""Import-scoped owner assignment and assigned-lead views (M2-A4, D-075).

Needed because source owners may not match app users, so managers assign those leads, and later
need to review current ownership and contact progress. Both unmatched and assigned views derive
from raw rows and current lead records rather than stored snapshots; imports.assignment_api calls
these functions. Assignment only fills empty owners (D-001), while assigned summaries follow
reassignments and use contact history to distinguish done from pending.
"""

import uuid
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import (
    ColumnElement,
    Select,
    String,
    and_,
    distinct,
    func,
    literal,
    select,
    type_coerce,
    update,
)
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.core.models import User, UserRole
from app.imports.errors import AssignErrorKind, AssignRejectedError
from app.imports.models import ColumnMapping, ImportFile, ImportStatus, RawRow
from app.imports.raw_keys import original_value_keys
from app.imports.upload import get_import_for_viewer
from app.leads.models import Company, Person, PersonEmail, Touch

OWNER_NAME_FIELD = "owner_name"
# Leads can be listed while the job runs (a partial view), but assigned only once it is done,
# so an assignment never races the job that is still writing owners.
LISTABLE_STATUSES = frozenset({ImportStatus.PROCESSING, ImportStatus.COMPLETED})

NOT_ASSIGNABLE_YET_MESSAGE = "Owners can be assigned after the import has completed."
USER_NOT_ASSIGNABLE_MESSAGE = "Choose an active user to assign the leads to."


@dataclass(frozen=True, slots=True)
class UnmatchedOwner:
    """One owner text that matched no user, with the unowned leads that carry it.

    Attributes:
        owner_group: The normalised text (trimmed, lower case); send it back to assign the group.
            Empty for the "no owner given" group.
        display_name: The text as first written in the file (empty for the blank group).
        lead_count: Distinct leads of this import that still have no owner.
    """

    owner_group: str
    display_name: str
    lead_count: int


@dataclass(frozen=True, slots=True)
class AssignmentResult:
    """What an assignment did: leads that got the owner, and leads already owned (left alone)."""

    assigned: int
    skipped: int


@dataclass(frozen=True, slots=True)
class AssignableUser:
    """An active rep a manager or admin can assign leads to."""

    id: uuid.UUID
    email: str


@dataclass(frozen=True, slots=True)
class AssignedRepSummary:
    """Current assigned, done and pending lead counts for one rep."""

    id: uuid.UUID
    email: str
    is_active: bool
    assigned: int
    done: int
    pending: int


@dataclass(frozen=True, slots=True)
class AssignedLead:
    """One current lead owner-linked to an import, with its contact-history state."""

    id: uuid.UUID
    first_name: str
    last_name: str | None
    email: str | None
    title: str | None
    company_name: str | None
    done: bool


@dataclass(frozen=True, slots=True)
class AssignedImportLeads:
    """The rep summary and an optional paged list for one selected rep."""

    reps: list[AssignedRepSummary]
    items: list[AssignedLead]
    total: int
    limit: int
    offset: int


AssignedLeadStatus = Literal["all", "done", "pending"]


def _trimmed(text: ColumnElement[str]) -> ColumnElement[str]:
    """SQL: the text without leading and trailing whitespace of any kind."""
    return func.regexp_replace(text, r"^\s+|\s+$", "", "g")


def _normalised(text: ColumnElement[str]) -> ColumnElement[str]:
    """SQL: the grouping form of an owner text, trimmed and lower case (the listing's key)."""
    return func.lower(_trimmed(text))


def _owner_key(db: Session, import_id: uuid.UUID) -> str | None:
    """The raw_rows.original_values key of the owner_name column, or None if it is unmapped.

    The key is derived from the saved headers with the pipeline's own rule (imports.raw_keys),
    so it matches how the raw rows were written.
    """
    columns = db.scalars(
        select(ColumnMapping)
        .where(ColumnMapping.import_file_id == import_id)
        .order_by(ColumnMapping.column_index)
    ).all()
    owner_columns = [c for c in columns if c.target_field == OWNER_NAME_FIELD]
    if not owner_columns:
        return None
    keys = original_value_keys([c.source_header or "" for c in columns], len(columns))
    return keys[columns.index(owner_columns[0])]


def _owner_text(owner_key: str | None) -> ColumnElement[str]:
    """SQL: the raw owner text of a row; empty when the column is unmapped or the cell is empty."""
    if owner_key is None:
        return literal("", String)
    cell = type_coerce(RawRow.original_values.op("->>")(owner_key), String)
    return func.coalesce(cell, "")


def _import_leads(import_id: uuid.UUID) -> Select[tuple[uuid.UUID]]:
    """Distinct leads (people) that rows of this import created or updated."""
    return select(RawRow.person_id).where(
        RawRow.import_file_id == import_id, RawRow.person_id.is_not(None)
    )


def list_unmatched_owners(db: Session, actor: User, import_id: uuid.UUID) -> list[UnmatchedOwner]:
    """List the owner texts of an import that left leads without an owner, biggest group first.

    Empty before the import starts processing. Reps cannot reach this (the route needs
    ASSIGN_LEADS); managers and admins see every import (imports.access).

    Raises:
        ImportNotFoundError: If the import does not exist or the actor may not see it.
    """
    import_file = get_import_for_viewer(db, actor, import_id)
    if import_file.status not in LISTABLE_STATUSES:
        return []
    text = _owner_text(_owner_key(db, import_id))
    group = _normalised(text)
    rows = db.execute(
        select(group, func.min(_trimmed(text)), func.count(distinct(Person.id)))
        .select_from(RawRow)
        .join(Person, Person.id == RawRow.person_id)
        .where(RawRow.import_file_id == import_id, Person.owner_id.is_(None))
        .group_by(group)
        .order_by(func.count(distinct(Person.id)).desc(), group)
    ).all()
    return [UnmatchedOwner(owner_group=g, display_name=d, lead_count=c) for g, d, c in rows]


def list_assigned_leads(
    db: Session,
    actor: User,
    import_id: uuid.UUID,
    *,
    owner_id: uuid.UUID | None = None,
    status: AssignedLeadStatus = "all",
    limit: int = 25,
    offset: int = 0,
) -> AssignedImportLeads:
    """Return SQL-counted rep summaries and, when selected, one rep's paged leads.

    A lead is done when at least one contact-history Touch exists. Distinct imported people
    prevent multiple raw rows for the same lead from inflating summary or detail counts. The
    owner join uses the current ``people.owner_id``, so reassignment moves counts immediately;
    inactive reps remain visible because assignment history is not removed on deactivation.

    Args:
        db: Open database session.
        actor: Admin allowed by VIEW_ASSIGNED_IMPORT_LEADS.
        import_id: Import whose linked leads are listed.
        owner_id: Optional rep selected for the detail list.
        status: Whether to include all, done or pending leads for that rep.
        limit: Maximum number of detail rows to return.
        offset: Number of matching detail rows to skip.

    Returns:
        Rep summary counts and an optional page of selected-rep leads.

    Raises:
        ImportNotFoundError: If the import does not exist or is not visible to the actor.
    """
    get_import_for_viewer(db, actor, import_id)
    contact_exists = select(Touch.id).where(Touch.person_id == Person.id).exists()
    assigned_people = (
        select(
            Person.id.label("person_id"),
            Person.owner_id.label("owner_id"),
            contact_exists.label("has_contact"),
        )
        .where(
            Person.id.in_(_import_leads(import_id).distinct()),
            Person.owner_id.is_not(None),
        )
        .subquery()
    )
    summary_rows = db.execute(
        select(
            User.id,
            User.email,
            User.is_active,
            func.count(assigned_people.c.person_id).label("assigned"),
            func.count(assigned_people.c.person_id)
            .filter(assigned_people.c.has_contact.is_(True))
            .label("done"),
            func.count(assigned_people.c.person_id)
            .filter(assigned_people.c.has_contact.is_(False))
            .label("pending"),
        )
        .select_from(assigned_people)
        .join(User, User.id == assigned_people.c.owner_id)
        .where(User.role == UserRole.REP)
        .group_by(User.id, User.email, User.is_active)
        .order_by(User.email, User.id)
    ).all()
    reps = [
        AssignedRepSummary(
            id=row.id,
            email=row.email,
            is_active=row.is_active,
            assigned=row.assigned,
            done=row.done,
            pending=row.pending,
        )
        for row in summary_rows
    ]

    if owner_id is None:
        return AssignedImportLeads(reps=reps, items=[], total=0, limit=limit, offset=offset)

    details = (
        select(
            Person.id,
            Person.first_name,
            Person.last_name,
            PersonEmail.address.label("email"),
            Person.title,
            Company.name.label("company_name"),
            assigned_people.c.has_contact.label("done"),
        )
        .select_from(assigned_people)
        .join(User, User.id == assigned_people.c.owner_id)
        .join(Person, Person.id == assigned_people.c.person_id)
        .outerjoin(Company, Company.id == Person.company_id)
        .outerjoin(
            PersonEmail,
            and_(PersonEmail.person_id == Person.id, PersonEmail.is_primary.is_(True)),
        )
        .where(User.id == owner_id, User.role == UserRole.REP)
    )
    if status == "done":
        details = details.where(assigned_people.c.has_contact.is_(True))
    elif status == "pending":
        details = details.where(assigned_people.c.has_contact.is_(False))

    total = db.scalar(select(func.count()).select_from(details.subquery())) or 0
    detail_rows = db.execute(
        details.order_by(Person.last_name.asc().nulls_last(), Person.first_name, Person.id)
        .limit(limit)
        .offset(offset)
    ).all()
    items = [
        AssignedLead(
            id=row.id,
            first_name=row.first_name,
            last_name=row.last_name,
            email=row.email,
            title=row.title,
            company_name=row.company_name,
            done=row.done,
        )
        for row in detail_rows
    ]
    return AssignedImportLeads(reps=reps, items=items, total=total, limit=limit, offset=offset)


def list_assignable_users(db: Session) -> list[AssignableUser]:
    """List active reps, ordered by email, for owner-assignment pickers."""
    rows = db.execute(
        select(User.id, User.email)
        .where(User.is_active.is_(True), User.role == UserRole.REP)
        .order_by(User.email)
    ).all()
    return [AssignableUser(id=user_id, email=email) for user_id, email in rows]


def assign_owner_group(
    db: Session,
    actor: User,
    import_id: uuid.UUID,
    owner_group: str,
    user_id: uuid.UUID,
    *,
    ip_address: str | None = None,
) -> AssignmentResult:
    """Give every still-unowned lead of one owner text in an import to one user (D-075).

    The group is matched on the same normalised text the listing returns. Only leads with no
    owner change (the UPDATE repeats the check), so a double click, a race or a lead that got an
    owner meanwhile is never overwritten; those leads are counted as skipped. One audit event
    records the counts and the target user, not the owner text (a permanent log holds no lead
    data). Commits.

    Raises:
        ImportNotFoundError: If the import does not exist or the actor may not see it.
        AssignRejectedError: NOT_ASSIGNABLE_YET if the import has not completed;
            USER_NOT_ASSIGNABLE if the user does not exist or is inactive.
    """
    import_file = get_import_for_viewer(db, actor, import_id)
    _require_completed(import_file)
    target = db.get(User, user_id)
    if target is None or not target.is_active:
        raise AssignRejectedError(AssignErrorKind.USER_NOT_ASSIGNABLE, USER_NOT_ASSIGNABLE_MESSAGE)

    group = _normalised(_owner_text(_owner_key(db, import_id)))
    wanted = _normalised(literal(owner_group, String))
    group_leads = select(RawRow.person_id).where(
        RawRow.import_file_id == import_id,
        RawRow.person_id.is_not(None),
        group == wanted,
    )
    in_group = db.scalar(select(func.count(distinct(Person.id))).where(Person.id.in_(group_leads)))
    updated = db.execute(
        update(Person)
        .where(Person.id.in_(group_leads), Person.owner_id.is_(None))
        .values(owner_id=user_id)
        .returning(Person.id)
    ).all()
    result = AssignmentResult(assigned=len(updated), skipped=max((in_group or 0) - len(updated), 0))
    record(
        db,
        action=AuditAction.IMPORT_OWNER_ASSIGNED,
        actor_user_id=actor.id,
        object_type="import_file",
        object_id=str(import_id),
        summary={
            "assigned_user_id": str(user_id),
            "assigned": result.assigned,
            "skipped": result.skipped,
            "blank_group": not owner_group.strip(),
        },
        ip_address=ip_address,
    )
    db.commit()
    return result


def _require_completed(import_file: ImportFile) -> None:
    """Refuse assignment while the job may still write owners.

    Raises:
        AssignRejectedError: NOT_ASSIGNABLE_YET unless the import is COMPLETED.
    """
    if import_file.status is not ImportStatus.COMPLETED:
        raise AssignRejectedError(AssignErrorKind.NOT_ASSIGNABLE_YET, NOT_ASSIGNABLE_YET_MESSAGE)
