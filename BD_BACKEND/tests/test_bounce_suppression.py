"""Tests for the persistent hard-bounce suppression list (app.compliance.bounce_suppression).

Needed because a lead that hard-bounced and was then deleted must not come back when the same
file is imported again: the row has to land in Rejected with reason "previously_bounced" (shown
as "previously bounced") and no person may be created. Runs on the real PostgreSQL test
session; all data is synthetic.
"""

from datetime import UTC, datetime

from factories.imports import make_import_file, make_import_report, make_raw_row
from factories.leads import make_person, make_person_email
from factories.mail import make_bounce_record
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.compliance.bounce_suppression import is_bounced, record_bounced_emails
from app.compliance.models import BouncedEmail
from app.leads.contracts import ImportContext, IngestSource, RowOutcomeKind, SourceRow
from app.leads.ingest import PREVIOUSLY_BOUNCED_REASON, ingest_row
from app.leads.models import Person, PersonEmail
from app.mail.bounces import handle_bounce
from app.mail.models import BounceKind

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)
ADDRESS = "john@example.com"


def _ingest(db: Session, email: str):  # noqa: ANN202
    """Ingest one synthetic row with the given email cell, as a fresh file would."""
    import_file = make_import_file(db)
    make_import_report(db, import_file=import_file)
    raw_row = make_raw_row(db, import_file=import_file)
    row = SourceRow(
        row_number=raw_row.row_number,
        values={"first_name": "John", "last_name": "Smith", "email": email},  # type: ignore[arg-type]
        raw_email=email,
        import_file_id=import_file.id,
        source_profile_id=None,
        default_country="United States",
    )
    ctx = ImportContext(
        import_file_id=import_file.id,
        uploaded_by=None,
        now=NOW,
        cooling_off_days=90,
        source=IngestSource.IMPORT,
    )
    return ingest_row(db, row, ctx)


def _person_count(db: Session) -> int:
    """How many people own the test address (other factories may add unrelated people)."""
    return (
        db.scalar(
            select(func.count())
            .select_from(PersonEmail)
            .where(PersonEmail.normalized_address == ADDRESS)
        )
        or 0
    )


def test_record_normalizes_and_is_idempotent(db_session: Session) -> None:
    """Padded mixed-case input is stored lowercase once; a repeat adds nothing."""
    assert record_bounced_emails(db_session, ["  John@Example.com ", "", "  "]) == 1
    assert record_bounced_emails(db_session, [ADDRESS]) == 0
    assert db_session.scalars(select(BouncedEmail.email_normalized)).all() == [ADDRESS]
    assert is_bounced(db_session, " JOHN@example.COM ")
    assert not is_bounced(db_session, "other@example.com")


def test_permanent_bounce_records_the_address_and_soft_bounce_does_not(
    db_session: Session,
) -> None:
    """handle_bounce lists the address on a permanent bounce only."""
    person = make_person(db_session)
    email = make_person_email(db_session, person=person, is_primary=True)
    soft = make_bounce_record(
        db_session, kind=BounceKind.TEMPORARY, person_email_id=email.id, outreach_message_id=None
    )
    handle_bounce(db_session, soft)
    assert not is_bounced(db_session, email.normalized_address)

    hard = make_bounce_record(
        db_session, kind=BounceKind.PERMANENT, person_email_id=email.id, outreach_message_id=None
    )
    handle_bounce(db_session, hard)
    assert is_bounced(db_session, email.normalized_address)


def test_bounced_lead_deleted_then_reimported_is_rejected(db_session: Session) -> None:
    """Import, hard-bounce, delete the lead, re-import: rejected as previously_bounced."""
    first = _ingest(db_session, ADDRESS)
    assert first.kind == RowOutcomeKind.IMPORTED and first.person_id is not None
    email = db_session.scalar(select(PersonEmail).where(PersonEmail.normalized_address == ADDRESS))
    assert email is not None
    handle_bounce(
        db_session,
        make_bounce_record(
            db_session,
            kind=BounceKind.PERMANENT,
            person_email_id=email.id,
            outreach_message_id=None,
        ),
    )
    db_session.flush()

    # The lead is deleted; the suppression row must survive (no link to people).
    db_session.execute(delete(Person).where(Person.id == first.person_id))
    db_session.expire_all()
    assert _person_count(db_session) == 0

    again = _ingest(db_session, ADDRESS)
    assert again.kind == RowOutcomeKind.REJECTED
    assert again.reason_code == PREVIOUSLY_BOUNCED_REASON == "previously_bounced"
    assert _person_count(db_session) == 0


def test_case_and_whitespace_variants_are_rejected(db_session: Session) -> None:
    """A padded, mixed-case cell hits the same suppression and creates nothing."""
    record_bounced_emails(db_session, [ADDRESS])
    outcome = _ingest(db_session, "  John@Example.com ")
    assert outcome.kind == RowOutcomeKind.REJECTED
    assert outcome.reason_code == PREVIOUSLY_BOUNCED_REASON
    assert _person_count(db_session) == 0


def test_bounced_address_blocks_update_of_an_existing_lead(db_session: Session) -> None:
    """A suppressed address is rejected even if a lead still exists: it is not updated."""
    first = _ingest(db_session, ADDRESS)
    assert first.kind == RowOutcomeKind.IMPORTED
    record_bounced_emails(db_session, [ADDRESS])
    assert _ingest(db_session, ADDRESS).kind == RowOutcomeKind.REJECTED
    assert _person_count(db_session) == 1
