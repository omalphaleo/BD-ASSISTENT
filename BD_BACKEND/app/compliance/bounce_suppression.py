"""Persistent hard-bounce suppression list: record an address, check an address.

Needed so a lead that hard-bounced and was later deleted is not re-created (and re-drafted by
AI) when the same import file is uploaded again. The bounce handler and erase-person call
record_bounced_emails(); the import ingest calls is_bounced() before touching a row.
Callers own the transaction; nothing here commits.
"""

import uuid
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.compliance.models import BouncedEmail
from app.core.clock import now
from app.core.services import normalize_email


def record_bounced_emails(
    db: Session,
    addresses: Iterable[str],
    *,
    source_campaign_id: uuid.UUID | None = None,
    bounce_reason: str | None = None,
) -> int:
    """Upsert addresses into the suppression list; returns how many were newly added.

    Addresses are trimmed and lower-cased, blanks are skipped, and an address already on the
    list keeps its first row (the earliest bounce wins), so calling this twice is harmless.
    """
    cleaned = {normalize_email(address) for address in addresses if address and address.strip()}
    if not cleaned:
        return 0
    moment = now()
    result = db.execute(
        insert(BouncedEmail)
        .values(
            [
                {
                    "id": uuid.uuid4(),
                    "email_normalized": address,
                    "bounced_at": moment,
                    "created_at": moment,
                    "source_campaign_id": source_campaign_id,
                    "bounce_reason": bounce_reason,
                }
                for address in sorted(cleaned)
            ]
        )
        .on_conflict_do_nothing(index_elements=["email_normalized"])
        .returning(BouncedEmail.id)
    )
    return len(result.all())


def is_bounced(db: Session, address: str) -> bool:
    """Tell whether an address (any case, with padding) is on the suppression list."""
    return (
        db.scalar(
            select(BouncedEmail.id).where(BouncedEmail.email_normalized == normalize_email(address))
        )
        is not None
    )
