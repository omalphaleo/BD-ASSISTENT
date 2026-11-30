"""Upload history: the list of import files a user may see, newest first (T-175).

Needed so the Import > Upload screen can show earlier uploads with their outcome counts. Read
only; the visibility rule is the one in imports.access (reps: own files; managers and admins:
all), applied here in the query so a rep never receives another user's rows.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.models import User, UserRole
from app.imports.models import ImportFile, ImportReport

# Upper bound for one page; the screen shows recent history, not an archive browser.
MAX_HISTORY_LIMIT = 200
DEFAULT_HISTORY_LIMIT = 50


def list_imports_for_viewer(
    db: Session, actor: User, *, limit: int = DEFAULT_HISTORY_LIMIT, offset: int = 0
) -> tuple[list[tuple[ImportFile, ImportReport | None]], int]:
    """Return one page of imports the actor may see, newest first, with their report if any.

    Args:
        db: Open session.
        actor: The signed-in user; decides which imports are visible.
        limit: Page size (the route caps it at MAX_HISTORY_LIMIT).
        offset: Rows to skip.

    Returns:
        (rows, total): each row is (import file, report or None for an import that has not
        been processed yet); total counts every visible import, not just this page.
    """
    visible = []
    if actor.role not in (UserRole.MANAGER, UserRole.ADMIN):
        visible.append(ImportFile.uploaded_by == actor.id)

    total = db.scalar(select(func.count()).select_from(ImportFile).where(*visible)) or 0
    statement = (
        select(ImportFile, ImportReport)
        .outerjoin(ImportReport, ImportReport.import_file_id == ImportFile.id)
        .where(*visible)
        # id breaks ties so paging is stable when two files share a timestamp.
        .order_by(ImportFile.created_at.desc(), ImportFile.id)
        .limit(limit)
        .offset(offset)
    )
    rows = [(import_file, report) for import_file, report in db.execute(statement).all()]
    return rows, total
