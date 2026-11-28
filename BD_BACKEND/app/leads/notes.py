"""Service for lead notes: add and list (M3-B4, colleague activity notes).

Needed so any BD user can leave a note on a lead ("called, asked to follow up in March") that
every colleague sees before contacting the person. Notes are never edited or deleted here. Each
new note also writes a `note.added` timeline event and a `lead.note_added` audit event holding
the note id only: the text can contain personal data, so it is kept out of the audit log and the
timeline. Changes are committed here; the routes in people_api.py are thin wrappers.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.core.models import User
from app.core.permissions import Permission, PermissionDeniedError, has_permission
from app.leads.flags import PersonNotFoundError
from app.leads.models import LeadEvent, LeadNote, Person

AUDIT_OBJECT_TYPE = "person"
NOTE_ADDED_EVENT = "note.added"


class NoteBodyError(Exception):
    """The note text is blank after trimming."""


@dataclass(frozen=True, slots=True)
class NoteView:
    """One note with its author's address, as the lead page shows it."""

    id: uuid.UUID
    author_id: uuid.UUID
    author_email: str
    body: str
    created_at: datetime


def _require(actor: User, permission: Permission) -> None:
    """Re-check the capability in the service so no other caller can skip it.

    Raises:
        PermissionDeniedError: If the actor's role does not grant it.
    """
    if not has_permission(actor, permission):
        raise PermissionDeniedError


def add_note(
    db: Session,
    actor: User,
    person_id: uuid.UUID,
    body: str,
    *,
    ip_address: str | None = None,
) -> NoteView:
    """Add a note to a lead as the actor; any BD user may do it.

    Raises:
        PermissionDeniedError: If the actor lacks ADD_NOTE.
        NoteBodyError: If the text is blank.
        PersonNotFoundError: If the lead does not exist.
    """
    _require(actor, Permission.ADD_NOTE)
    text = body.strip()
    if not text:
        raise NoteBodyError
    if db.get(Person, person_id) is None:
        raise PersonNotFoundError
    note = LeadNote(person_id=person_id, author_id=actor.id, body=text)
    db.add(note)
    db.flush()
    db.add(
        LeadEvent(
            person_id=person_id,
            event_type=NOTE_ADDED_EVENT,
            detail={"note_id": str(note.id)},
            actor_id=actor.id,
        )
    )
    record(
        db,
        action=AuditAction.LEAD_NOTE_ADDED,
        actor_user_id=actor.id,
        object_type=AUDIT_OBJECT_TYPE,
        object_id=str(person_id),
        summary={"note_id": str(note.id)},
        ip_address=ip_address,
    )
    db.commit()
    return NoteView(note.id, actor.id, actor.email, note.body, note.created_at)


def list_notes(
    db: Session, actor: User, person_id: uuid.UUID, *, limit: int, offset: int
) -> tuple[list[NoteView], int]:
    """List a lead's notes, newest first; every BD user sees every note (D-001, D-026).

    Raises:
        PermissionDeniedError: If the actor lacks VIEW_ALL_LEADS.
        PersonNotFoundError: If the lead does not exist.
    """
    _require(actor, Permission.VIEW_ALL_LEADS)
    if db.get(Person, person_id) is None:
        raise PersonNotFoundError
    rows = db.execute(
        select(LeadNote.id, LeadNote.author_id, User.email, LeadNote.body, LeadNote.created_at)
        .join(User, User.id == LeadNote.author_id)
        .where(LeadNote.person_id == person_id)
        .order_by(LeadNote.created_at.desc(), LeadNote.id)
        .limit(limit)
        .offset(offset)
    ).all()
    total = (
        db.scalar(select(func.count()).select_from(LeadNote).where(LeadNote.person_id == person_id))
        or 0
    )
    return [NoteView(*row) for row in rows], total
