"""Find or create the mail thread of a person's sequence and keep its Message-IDs (M5-A6).

Needed so the three emails of one sequence share a conversation: step 1 creates the thread
(M5-A6 decision 1), steps 2 and 3 reply inside it, and a reply in M6 is matched through the
thread's Message-IDs and its match token (D-016). Used by the sender helpers in senders.py and
by MockSender; it never commits, the caller owns the transaction.
"""

import secrets
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.mail.models import MailThread
from app.outreach.models import OutreachMessage

# 24 random bytes give a 32-character URL-safe token, well inside match_token's String(64).
_MATCH_TOKEN_BYTES = 24


class ThreadNotFoundError(Exception):
    """A follow-up has no thread: step 1 was never sent, so there is nothing to reply to."""


def find_thread(db: Session, message: OutreachMessage) -> MailThread | None:
    """The thread of this message's person and campaign, or None before step 1 was sent."""
    return db.scalars(
        select(MailThread).where(
            MailThread.person_id == message.person_id,
            MailThread.campaign_id == message.campaign_id,
        )
    ).first()


def get_or_create_thread(db: Session, message: OutreachMessage) -> MailThread:
    """Return the message's thread, creating it (step 1) and linking the queue row to it.

    Idempotent: a second call for the same person and campaign finds the first thread. Two
    steps of one sequence never send at the same time (step 2 waits for step 1, and the send
    pipeline holds the row lock), so the lookup-then-insert needs no extra lock.
    """
    thread = find_thread(db, message)
    if thread is None:
        thread = MailThread(
            person_id=message.person_id,
            campaign_id=message.campaign_id,
            mailbox_id=message.mailbox_id,
            match_token=secrets.token_urlsafe(_MATCH_TOKEN_BYTES),
        )
        db.add(thread)
        db.flush()
    if message.thread_id != thread.id:
        message.thread_id = thread.id
        db.flush()
    return thread


def require_thread(db: Session, message: OutreachMessage) -> MailThread:
    """The thread a follow-up replies in, linked to the queue row.

    Raises:
        ThreadNotFoundError: No thread exists yet (step 1 was not sent).
    """
    thread = find_thread(db, message)
    if thread is None:
        raise ThreadNotFoundError
    if message.thread_id != thread.id:
        message.thread_id = thread.id
        db.flush()
    return thread


def earlier_message_ids(thread: MailThread) -> tuple[str, ...]:
    """The Message-IDs already in the thread, oldest first."""
    stored = thread.internet_message_ids
    return tuple(stored) if isinstance(stored, list) else ()


def record_message_id(db: Session, thread: MailThread, message_id: str) -> None:
    """Append a sent Message-ID to the thread (once). A new list is assigned so SQLAlchemy sees
    the change to the JSONB column.
    """
    current = earlier_message_ids(thread)
    if message_id not in current:
        thread.internet_message_ids = [*current, message_id]
        db.flush()


def conversation_id_of(thread_id: uuid.UUID) -> str:
    """The conversation id the mock reports: the thread's own id. `mail_threads.conversation_id`
    stays empty in mock mode (Microsoft's id arrives with Graph, M7).
    """
    return str(thread_id)
