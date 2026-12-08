"""Tests for app.mail.bounces: what a bounce does to a same-name, same-company pair (T-354).

Needed because a permanent bounce must stop the waiting emails, flag the address invalid and
fold the bounced record into its twin without losing history, while a soft bounce must change
nothing (D-096, D-073). Runs on the real PostgreSQL test session; all data is synthetic.
"""

from factories.imports import make_import_file, make_raw_row
from factories.leads import make_person, make_person_email
from factories.mail import make_bounce_record, make_planned_messages
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.core.clock import now
from app.leads.matching import record_possible_duplicate
from app.leads.models import MergeRecord, Person, PersonEmail
from app.mail.bounces import handle_bounce
from app.mail.models import BounceKind
from app.outreach.models import OutreachMessage, OutreachMessageStatus


def _bounced_pair(db: Session, kind: BounceKind = BounceKind.PERMANENT):
    """Step 1 sent to person A, a same-name twin B with a valid address, and a bounce on A."""
    _, _, messages = make_planned_messages(db)
    first = messages[0]
    first.status = OutreachMessageStatus.SENT
    first.scheduled_for = first.sent_at = now()
    twin = make_person(db)
    twin_email = make_person_email(db, person=twin, is_primary=True)
    pair = record_possible_duplicate(db, first.person_id, twin.id)
    assert pair is not None
    raw_row = make_raw_row(db, import_file=make_import_file(db), person_id=first.person_id)
    bounce = make_bounce_record(
        db, kind=kind, outreach_message_id=first.id, person_email_id=first.person_email_id
    )
    db.flush()
    return messages, twin, twin_email, raw_row, bounce


def test_permanent_bounce_merges_into_the_twin_and_keeps_history(db_session: Session) -> None:
    """Permanent bounce: address kept but invalid, follow-ups cancelled, person merged, audited."""
    messages, twin, twin_email, raw_row, bounce = _bounced_pair(db_session)
    bounced_person_id = messages[0].person_id

    record = handle_bounce(db_session, bounce)
    db_session.flush()
    db_session.expire_all()

    assert isinstance(record, MergeRecord)
    assert record.survivor_id == twin.id and record.absorbed_person_id == bounced_person_id
    assert db_session.get(Person, bounced_person_id) is None
    bounced_email = db_session.get(PersonEmail, messages[0].person_email_id)
    assert bounced_email is not None and bounced_email.is_invalid
    assert bounced_email.person_id == twin.id and not bounced_email.is_primary
    assert not db_session.get(PersonEmail, twin_email.id).is_invalid
    assert [db_session.get(OutreachMessage, m.id).status for m in messages[1:]] == [
        OutreachMessageStatus.CANCELLED
    ] * 2
    assert db_session.get(OutreachMessage, messages[0].id).status == OutreachMessageStatus.SENT
    db_session.refresh(raw_row)
    assert raw_row.person_id == twin.id
    audit = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "duplicate.auto_merged_on_bounce")
    ).all()
    assert len(audit) == 1 and audit[0].summary["survivor_id"] == str(twin.id)


def test_temporary_bounce_changes_nothing(db_session: Session) -> None:
    """Soft bounce: the address stays valid, messages stay queued, no merge, no audit row."""
    messages, twin, _, _, bounce = _bounced_pair(db_session, BounceKind.TEMPORARY)

    assert handle_bounce(db_session, bounce) is None
    db_session.expire_all()

    email = db_session.get(PersonEmail, messages[0].person_email_id)
    assert email is not None and not email.is_invalid
    assert db_session.get(Person, messages[0].person_id) is not None
    assert db_session.get(OutreachMessage, messages[1].id).status == messages[1].status
    assert not db_session.scalars(
        select(AuditLog).where(AuditLog.action == "duplicate.auto_merged_on_bounce")
    ).all()


def test_permanent_bounce_without_a_twin_only_invalidates_and_cancels(
    db_session: Session,
) -> None:
    """No open same-name pair: address invalid and follow-ups cancelled, person not merged."""
    _, _, messages = make_planned_messages(db_session)
    messages[0].status = OutreachMessageStatus.SENT
    messages[0].scheduled_for = messages[0].sent_at = now()
    bounce = make_bounce_record(
        db_session, outreach_message_id=messages[0].id, person_email_id=messages[0].person_email_id
    )

    assert handle_bounce(db_session, bounce) is None
    db_session.expire_all()

    assert db_session.get(PersonEmail, messages[0].person_email_id).is_invalid
    assert db_session.get(Person, messages[0].person_id) is not None
    assert db_session.get(OutreachMessage, messages[1].id).status == OutreachMessageStatus.CANCELLED
