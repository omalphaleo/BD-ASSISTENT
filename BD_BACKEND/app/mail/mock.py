"""MockSender: stores the exact email in the Outbox and transmits nothing (M5-A6).

Needed because M5 has no real mail connection (Graph arrives in M7, real sending is gated until
M8, D-058, D-103): the send pipeline calls the Sender contract and this implementation keeps the
finished email in `outbox_messages` so reps and admins can open it "as the recipient sees it".
It is idempotent (one copy per queue row), never commits (the send pipeline owns the
transaction) and opens no network connection; the import guard in test_m5_imports.py checks that.
"""

from typing import Final

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.clock import now
from app.mail.contracts import RenderedEmail, SendResult
from app.mail.models import MailThread, OutboxMessage
from app.mail.rendering import MATCH_HEADER
from app.mail.threads import record_message_id
from app.outreach.models import Mailbox, OutreachMessage

# Header names stored with the copy: what a real send would carry.
HEADER_FROM: Final = "From"
HEADER_MESSAGE_ID: Final = "Message-ID"
HEADER_IN_REPLY_TO: Final = "In-Reply-To"
HEADER_REFERENCES: Final = "References"


def build_headers(email: RenderedEmail, from_address: str) -> dict[str, str]:
    """The headers a real send would carry (threading ids and the custom match header).

    There is deliberately no List-Unsubscribe header: Graph cannot set it (D-079, Q-COMP-04).
    """
    headers = {
        HEADER_FROM: from_address,
        HEADER_MESSAGE_ID: email.message_id,
        MATCH_HEADER: email.match_token,
    }
    if email.in_reply_to:
        headers[HEADER_IN_REPLY_TO] = email.in_reply_to
    if email.references:
        headers[HEADER_REFERENCES] = " ".join(email.references)
    return headers


class MockSender:
    """Implements `Sender` for one queue row: the copy is stored under that row's id."""

    def __init__(self, db: Session, message: OutreachMessage) -> None:
        self._db = db
        self._message = message

    def send(self, email: RenderedEmail) -> SendResult:
        """Store the first email of a sequence.

        Raises:
            ValueError: The email is a reply (it has In-Reply-To); use `reply_in_thread`.
        """
        if email.in_reply_to is not None:
            raise ValueError("A first email cannot carry In-Reply-To")
        return self._store(email)

    def reply_in_thread(self, email: RenderedEmail) -> SendResult:
        """Store a follow-up that replies in the existing thread.

        Raises:
            ValueError: The email has no In-Reply-To, so it would not stay in the thread.
        """
        if email.in_reply_to is None:
            raise ValueError("A follow-up must carry In-Reply-To")
        return self._store(email)

    def _store(self, email: RenderedEmail) -> SendResult:
        """Insert the copy once; a repeat for the same queue row returns the stored result."""
        existing = self._existing_copy()
        if existing is not None:
            return self._result(existing)
        mailbox = self._db.get(Mailbox, email.mailbox_id)
        assert mailbox is not None  # the queue row's mailbox_id is RESTRICT, so it exists
        copy = OutboxMessage(
            outreach_message_id=self._message.id,
            to_address=email.to_address,
            subject=email.subject,
            body_html=email.html_body,
            body_text=email.text_body,
            headers=build_headers(email, mailbox.address),
            # Name, type, size and hash only: the stored copy never holds the file bytes.
            attachments=[
                {
                    "filename": item.filename,
                    "content_type": item.content_type,
                    "size_bytes": len(item.content),
                    "sha256": item.sha256,
                }
                for item in email.attachments
            ],
            internet_message_id=email.message_id,
            created_at=now(),
        )
        try:
            # A savepoint: if another worker stored the same row first, only this insert rolls
            # back and the other worker's copy is returned (the unique constraints decide).
            with self._db.begin_nested():
                self._db.add(copy)
                self._db.flush()
        except IntegrityError:
            existing = self._existing_copy()
            if existing is None:
                raise
            return self._result(existing)
        self._record_in_thread(email.message_id)
        return self._result(copy)

    def _existing_copy(self) -> OutboxMessage | None:
        """The stored copy of this queue row, if any."""
        return self._db.scalars(
            select(OutboxMessage).where(OutboxMessage.outreach_message_id == self._message.id)
        ).one_or_none()

    def _record_in_thread(self, message_id: str) -> None:
        """Add the Message-ID to the thread so a follow-up and a reply can point at it."""
        if self._message.thread_id is None:
            return
        thread = self._db.get(MailThread, self._message.thread_id)
        if thread is not None:
            record_message_id(self._db, thread, message_id)

    def _result(self, copy: OutboxMessage) -> SendResult:
        """What the pipeline gets back: the stored id, the conversation and the stored time."""
        return SendResult(
            message_id=copy.internet_message_id,
            conversation_id=str(self._message.thread_id or ""),
            sent_at=copy.created_at,
        )
