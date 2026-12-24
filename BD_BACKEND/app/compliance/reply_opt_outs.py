"""Record an opt-out that a prospect asked for in a reply, with no human actor (M6-A3, D-080).

Needed because an unsubscribe reply must suppress the sender at once, without waiting for a
person (D-066, source "reply"). The inbound pipeline calls it after the fixed unsubscribe rules
match, so no AI is involved. Idempotent: an address that is already opted out is left as it is.
Never commits; the caller owns the transaction. The audit summary holds flags only, never the
address or any reply text.
"""

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.compliance.models import OptOut, OptOutSource
from app.compliance.opt_outs import AUDIT_OBJECT_TYPE, _normalized_address

REPLY_OPT_OUT_REASON = "Asked to unsubscribe by email reply"


def _active_opt_out(db: Session, address: str) -> OptOut | None:
    """The opt-out currently in force for a normalized address, if any."""
    return db.scalars(
        select(OptOut).where(OptOut.email_normalized == address, OptOut.removed_at.is_(None))
    ).first()


def has_active_opt_out(db: Session, addresses: set[str]) -> bool:
    """True when any of the normalized addresses is currently opted out (D-066)."""
    return (
        db.scalars(
            select(OptOut.id)
            .where(OptOut.email_normalized.in_(addresses), OptOut.removed_at.is_(None))
            .limit(1)
        ).first()
        is not None
    )


def opt_out_recorded_since(db: Session, address: str, moment: datetime) -> bool:
    """True when an opt-out for the normalized address, active or removed, dates from `moment` on.

    For an email that arrived at `moment` this means it was already acted on, for example when a
    mailbox resync reads it again (T-676).
    """
    return (
        db.scalars(
            select(OptOut.id)
            .where(OptOut.email_normalized == address, OptOut.created_at >= moment)
            .limit(1)
        ).first()
        is not None
    )


def record_reply_opt_out(
    db: Session, *, email: str, inbound_message_id: uuid.UUID | None
) -> OptOut:
    """Opt the sender of an unsubscribe reply out (source `reply`, no actor).

    Args:
        email: The sender's address; it is trimmed and lowercased like every opt-out.
        inbound_message_id: The stored reply, or None for the D-080 exception where nothing was
            stored. Only whether it exists is audited.

    Returns:
        The new opt-out, or the active one that already existed.

    Raises:
        OptOutEmailError: If the address is blank, too long or not shaped like an email.
    """
    address = _normalized_address(email)
    existing = _active_opt_out(db, address)
    if existing is not None:
        return existing
    opt_out = OptOut(
        email_normalized=address,
        source=OptOutSource.REPLY,
        reason=REPLY_OPT_OUT_REASON,
        created_by=None,
    )
    try:
        # Savepoint: the partial unique index decides a race, and only this insert rolls back.
        with db.begin_nested():
            db.add(opt_out)
            db.flush()
    except IntegrityError:
        existing = _active_opt_out(db, address)
        if existing is None:
            raise
        return existing
    record(
        db,
        action=AuditAction.OPT_OUT_ADDED,
        object_type=AUDIT_OBJECT_TYPE,
        object_id=str(opt_out.id),
        summary={
            "source": OptOutSource.REPLY.value,
            "reason_given": True,
            "reply_stored": inbound_message_id is not None,
        },
    )
    return opt_out
