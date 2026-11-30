"""Tests for GET /imports, the upload history list, on a real PostgreSQL database (T-175).

Needed because the Upload tab shows earlier uploads: the list must be newest first, carry the
stored report counts (null before processing), and keep the visibility rule (reps see only
their own files, managers see all). It drives the real app with synthetic users and files.
"""

from datetime import timedelta

from factories.imports import make_import_file, make_import_report
from sqlalchemy.orm import Session
from test_import_upload import _client, _make_user, app, storage_dir  # noqa: F401  (fixtures)

from app.core.clock import now
from app.core.models import UserRole
from app.imports.models import ImportStatus

HISTORY_URL = "/imports"


def test_anonymous_gets_401(app, db_session: Session) -> None:  # noqa: F811
    """No session: the history list answers 401 like every import endpoint."""
    assert _client(db_session, app, None).get(HISTORY_URL).status_code == 401


def test_list_is_newest_first_with_report_counts(app, db_session: Session) -> None:  # noqa: F811
    """A processed import shows its stored counts; an unprocessed one shows nulls; newest first."""
    manager = _make_user(db_session, UserRole.MANAGER)
    older = make_import_file(
        db_session,
        status=ImportStatus.COMPLETED,
        row_count=10,
        created_at=now() - timedelta(days=2),
    )
    make_import_report(db_session, import_file=older, imported=7, quarantined=2, duplicates_found=1)
    newer = make_import_file(db_session, status=ImportStatus.UPLOADED, row_count=3)

    body = _client(db_session, app, manager).get(HISTORY_URL).json()

    assert body["total"] == 2
    assert [item["id"] for item in body["items"]] == [str(newer.id), str(older.id)]
    assert body["items"][0]["imported"] is None
    assert body["items"][1]["imported"] == 7
    assert body["items"][1]["quarantined"] == 2
    assert body["items"][1]["duplicates_found"] == 1


def test_rep_sees_only_own_files(app, db_session: Session) -> None:  # noqa: F811
    """A rep gets their own uploads only; the total counts only visible files."""
    rep = _make_user(db_session, UserRole.REP)
    other = _make_user(db_session, UserRole.REP, name="other")
    mine = make_import_file(db_session, uploaded_by=rep.id)
    make_import_file(db_session, uploaded_by=other.id)

    body = _client(db_session, app, rep).get(HISTORY_URL).json()

    assert body["total"] == 1
    assert [item["id"] for item in body["items"]] == [str(mine.id)]
