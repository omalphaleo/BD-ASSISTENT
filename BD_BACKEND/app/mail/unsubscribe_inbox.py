"""Show a D-080 "Unsubscribe" email in the Inbox, linked to the email it answers (T-676).

Needed because that email is a new message outside any thread: it opted the sender out but left
nothing a rep could see. The poller calls this after the opt-out is saved; the entry is stored
under the thread of the latest email this mailbox sent to the sender, classified by the fixed
rule (no AI) and already handled, so the Inbox, the Dashboard and the reply alert treat it like
any reply. Never commits; the caller owns the transaction.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.leads.models import PersonEmail
from app.mail.inbound import IngestKind, store_reply
from app.mail.models import MailThread
from app.mail.reply_actions import apply_reply_outcome
from app.mail.reply_contracts import InboundCandidate
from app.mail.triage import TriageResult, classify_by_unsubscribe_rule
from app.outreach.models import OutreachMessage, OutreachMessageStatus


def _thread_emailed(db: Session, mailbox_id: uuid.UUID, address: str) -> MailThread | None:
    """The thread of the latest email this mailbox sent to the address.

    Returns None when nothing was sent, or when the sent emails belong to different leads:
    the app never guesses which lead wrote.
    """
    rows = db.execute(
        select(MailThread, OutreachMessage.person_id)
        .join(OutreachMessage, OutreachMessage.thread_id == MailThread.id)
        .join(PersonEmail, PersonEmail.id == OutreachMessage.person_email_id)
        .where(
            MailThread.mailbox_id == mailbox_id,
            OutreachMessage.status == OutreachMessageStatus.SENT,
            PersonEmail.normalized_address == address,
        )
        .order_by(OutreachMessage.sent_at.desc())
    ).all()
    if not rows or len({person_id for _, person_id in rows}) > 1:
        return None
    return rows[0][0]


def store_unsubscribe_in_inbox(db: Session, candidate: InboundCandidate) -> uuid.UUID | None:
    """Store the unsubscribe email as an Inbox entry, once.

    Args:
        db: Session of the poll; the caller commits.
        candidate: The email the D-080 exception applied to.

    Returns:
        The new reply's id, or None when no sent email matches or it is already stored.
    """
    sender = candidate.from_address.strip().lower()
    thread = _thread_emailed(db, candidate.mailbox_id, sender)
    if thread is None:
        return None
    result = store_reply(db, thread, candidate, sender)
    if result.kind is not IngestKind.STORED or result.inbound is None:
        return None
    classification = classify_by_unsubscribe_rule(db, result.inbound)
    apply_reply_outcome(db, result.inbound, TriageResult(classification=classification))
    return result.inbound.id
