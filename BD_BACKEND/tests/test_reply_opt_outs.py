"""Tests of the reply-driven opt-out helper on a real PostgreSQL (M6-A3, D-066, D-080).

Needed because an unsubscribe reply must suppress the sender with no human actor, exactly once,
and leave an audit event that holds no address. Data is synthetic.
"""

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.services import AuditAction
from app.compliance.models import OptOut, OptOutSource
from app.compliance.opt_outs import OptOutEmailError
from app.compliance.reply_opt_outs import record_reply_opt_out


def _count(db: Session) -> int:
    """Number of opt-out rows."""
    return db.scalar(select(func.count()).select_from(OptOut)) or 0


def test_reply_opt_out_has_source_reply_and_no_actor(db_session: Session) -> None:
    """The row is normalized, source reply, no creator, and still active."""
    opt_out = record_reply_opt_out(
        db_session, email="  Jane@Acme.Example ", inbound_message_id=None
    )
    assert opt_out.email_normalized == "jane@acme.example"
    assert opt_out.source is OptOutSource.REPLY
    assert opt_out.created_by is None and opt_out.removed_at is None


def test_second_call_is_a_no_op(db_session: Session) -> None:
    """An address already opted out returns the same row and adds neither row nor audit."""
    first = record_reply_opt_out(db_session, email="jane@acme.example", inbound_message_id=None)
    second = record_reply_opt_out(db_session, email="JANE@acme.example", inbound_message_id=None)
    assert second.id == first.id and _count(db_session) == 1
    events = db_session.scalars(
        select(AuditLog).where(AuditLog.action == AuditAction.OPT_OUT_ADDED)
    ).all()
    assert len(events) == 1


def test_audit_event_has_no_actor_and_no_address(db_session: Session) -> None:
    """The audit row has no actor and a summary of flags only: no address or reason text."""
    record_reply_opt_out(db_session, email="jane@acme.example", inbound_message_id=None)
    event = db_session.scalars(
        select(AuditLog).where(AuditLog.action == AuditAction.OPT_OUT_ADDED)
    ).one()
    assert event.actor_user_id is None
    assert event.summary == {"source": "reply", "reason_given": True, "reply_stored": False}
    assert "acme" not in str(event.summary)


def test_invalid_address_is_rejected(db_session: Session) -> None:
    """A blank or malformed sender raises OptOutEmailError and stores nothing."""
    for bad in ("", "not-an-email"):
        with pytest.raises(OptOutEmailError):
            record_reply_opt_out(db_session, email=bad, inbound_message_id=None)
    assert _count(db_session) == 0


def test_removed_opt_out_allows_a_new_one(db_session: Session) -> None:
    """After a manager removed the opt-out, a new unsubscribe reply creates a fresh active row."""
    from app.core.clock import now

    first = record_reply_opt_out(db_session, email="jane@acme.example", inbound_message_id=None)
    first.removed_at = now()
    first.removal_reason = "Prospect asked to be contacted again"  # the table requires a reason
    db_session.flush()
    second = record_reply_opt_out(db_session, email="jane@acme.example", inbound_message_id=None)
    assert second.id != first.id and _count(db_session) == 2
