"""Reads whether real sending is switched on (D-081): the one fact the interface may show.

Needed so every signed-in screen that shows sending or sent counts can say "test mode" truthfully
without exposing any other compliance or sending setting. It only reads the singleton
`compliance_gate_status` row; changing it stays with the admin-only activation flow.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.compliance.models import ComplianceGateStatus


def read_real_sending_enabled(db: Session) -> bool | None:
    """Return True or False from the gate row, or None when the row cannot be found.

    None means "unknown": callers must then claim neither test mode nor real sending, because
    guessing either way could mislead a person about whether emails leave the system.
    """
    return db.scalars(select(ComplianceGateStatus.real_sending_enabled).limit(1)).first()
