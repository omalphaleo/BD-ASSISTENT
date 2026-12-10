"""Erase a person: remove their personal data, keep the "never contact again" (M3-B6, D-099).

Needed to honour a request to delete someone's data while making sure they are never contacted
again. An admin erases one person: the person row is deleted and the database cascades to
everything that belongs to them (addresses, phones, profiles, notes, timeline, contact history,
flags, campaign rows, mail threads and replies, import changes, merge records, possible-duplicate
pairs). The original imported rows (raw_rows, found by person or by the person's address) are
deleted explicitly, and the quarantine records that hold the same data go with them. Their
addresses stay on the opt-out list (an active opt-out is created where one is missing), and an
ErasureRecord keeps only counts. The whole erase is one transaction: a failure leaves nothing
half-erased. Counts are worked out by following the foreign keys that cascade, from the table
metadata, so a table added later is counted and erased without editing this module. The reason
is free text and may name a person: it is stored on the ErasureRecord only, never in the audit
log. Stored replies (built in M6) are covered by the same cascade through the mail thread.
"""

import uuid
from collections import deque

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import app.models  # noqa: F401  (puts every table on Base.metadata, which the cascade walk reads)
from app.audit.services import AuditAction, record
from app.compliance.bounce_suppression import record_bounced_emails
from app.compliance.models import ErasureRecord, OptOut, OptOutSource
from app.core.models import User
from app.core.permissions import Permission, PermissionDeniedError, has_permission
from app.db import Base
from app.imports.models import RawRow
from app.leads.models import Person, PersonEmail

AUDIT_OBJECT_TYPE = "person"
OPT_OUT_REASON = "Person erased on request (D-099)"


class ErasePersonNotFoundError(Exception):
    """The person id does not exist."""


class ErasureReasonError(Exception):
    """The reason is blank after trimming."""


def _cascade_counts(db: Session, roots: dict[str, set[uuid.UUID]]) -> dict[str, int]:
    """Count the rows the database will delete, per table, starting from the given rows.

    Follows every foreign key declared ON DELETE CASCADE from the table metadata, level by
    level, so rows reached indirectly (a reply under a mail thread under the person) are counted
    too. Tables without a single-column primary key are skipped (none hold person data today).

    Returns:
        Table name to number of rows, for tables with at least one row.
    """
    found: dict[str, set[uuid.UUID]] = {name: set(ids) for name, ids in roots.items() if ids}
    queue = deque((name, set(ids)) for name, ids in found.items())
    while queue:
        parent_name, parent_ids = queue.popleft()
        for table in Base.metadata.sorted_tables:
            primary_key = list(table.primary_key.columns)
            if len(primary_key) != 1:
                continue
            for column in table.columns:
                for foreign_key in column.foreign_keys:
                    if (
                        foreign_key.column.table.name != parent_name
                        or (foreign_key.ondelete or "").upper() != "CASCADE"
                    ):
                        continue
                    child_ids = set(
                        db.scalars(select(primary_key[0]).where(column.in_(list(parent_ids))))
                    )
                    new_ids = child_ids - found.get(table.name, set())
                    if new_ids:
                        found.setdefault(table.name, set()).update(new_ids)
                        queue.append((table.name, new_ids))
    return {name: len(ids) for name, ids in sorted(found.items())}


def _keep_addresses_opted_out(db: Session, actor: User, addresses: set[str]) -> int:
    """Make sure every address has an active opt-out; return how many were created.

    The opt-out is the only trace that stays: it is how the erased person is never contacted
    again. opt_outs has no link to people, so it survives the delete.
    """
    created = 0
    for address in sorted(addresses):
        already = db.scalar(
            select(OptOut.id).where(OptOut.email_normalized == address, OptOut.removed_at.is_(None))
        )
        if already is not None:
            continue
        try:
            # A savepoint, so a concurrent opt-out for the same address (unique index) is
            # treated as "already opted out" without losing the rest of the erase.
            with db.begin_nested():
                db.add(
                    OptOut(
                        email_normalized=address,
                        source=OptOutSource.MANUAL,
                        reason=OPT_OUT_REASON,
                        created_by=actor.id,
                    )
                )
        except IntegrityError:
            continue
        created += 1
    return created


def erase_person(
    db: Session,
    actor: User,
    person_id: uuid.UUID,
    *,
    reason: str,
    ip_address: str | None = None,
) -> tuple[ErasureRecord, int]:
    """Erase one person and everything that belongs to them (D-099); admin only.

    Returns:
        The ErasureRecord (counts only) and the number of opt-outs created to keep the
        person's addresses suppressed.

    Raises:
        PermissionDeniedError: If the actor lacks ERASE_PERSON (admin only).
        ErasureReasonError: If the reason is blank.
        ErasePersonNotFoundError: If the person does not exist.
    """
    if not has_permission(actor, Permission.ERASE_PERSON):
        raise PermissionDeniedError
    cleaned_reason = reason.strip()
    if not cleaned_reason:
        raise ErasureReasonError
    # Locked so a merge or an import update cannot attach new data while we delete.
    person = db.get(Person, person_id, with_for_update=True)
    if person is None:
        raise ErasePersonNotFoundError

    own_addresses = set(
        db.scalars(select(PersonEmail.normalized_address).where(PersonEmail.person_id == person_id))
    )
    linked_row_addresses = {
        address
        for address in db.scalars(
            select(RawRow.email_normalized).where(RawRow.person_id == person_id)
        )
        if address
    }
    addresses = own_addresses | linked_row_addresses
    # Original rows: those linked to the person, and unlinked ones (quarantined) that carry one
    # of the person's addresses.
    raw_row_ids = set(
        db.scalars(
            select(RawRow.id).where(
                (RawRow.person_id == person_id) | RawRow.email_normalized.in_(addresses)
            )
        )
    )

    counts = _cascade_counts(db, {"people": {person_id}, "raw_rows": raw_row_ids})
    opt_outs_created = _keep_addresses_opted_out(db, actor, addresses)
    # Addresses flagged invalid (bounced) stay on the bounce list after the person is gone,
    # so a later re-import of the same dump does not bring the dead address back.
    record_bounced_emails(
        db,
        db.scalars(
            select(PersonEmail.normalized_address).where(
                PersonEmail.person_id == person_id, PersonEmail.is_invalid.is_(True)
            )
        ),
        bounce_reason="bounced address of an erased person",
    )

    if raw_row_ids:
        db.execute(delete(RawRow).where(RawRow.id.in_(raw_row_ids)))
    # Core delete: the database cascades to every child table, which the ORM would not do for
    # tables this module does not know.
    db.execute(delete(Person).where(Person.id == person_id))

    erasure = ErasureRecord(
        former_person_id=person_id,
        erased_by=actor.id,
        reason=cleaned_reason,
        removed_counts=counts,
    )
    db.add(erasure)
    db.flush()
    record(
        db,
        action=AuditAction.PERSON_ERASED,
        actor_user_id=actor.id,
        object_type=AUDIT_OBJECT_TYPE,
        object_id=str(person_id),
        summary={"removed_counts": counts, "opt_outs_added": opt_outs_created},
        ip_address=ip_address,
    )
    db.commit()
    # The deleted rows may still sit in the session; forget them.
    db.expire_all()
    return erasure, opt_outs_created
