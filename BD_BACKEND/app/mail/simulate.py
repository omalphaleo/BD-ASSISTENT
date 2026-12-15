"""Build a simulated reply to a stored Outbox email (M6-A1).

Needed because the mock environment has no real inbox: the Simulate reply screen (M6-A7) asks
this service for an `InboundCandidate` that looks exactly like a prospect's reply (right
In-Reply-To, References and match token), then feeds it through the normal pipeline. It refuses
unless the sender is the MockSender, so simulation can never run against real sending. It only
reads; it stores nothing, commits nothing and writes no audit event (A7 audits, D-105 context).
"""

import uuid
from typing import Final

from sqlalchemy.orm import Session

from app.core.clock import now
from app.mail.mock import MockSender
from app.mail.models import MailThread, OutboxMessage
from app.mail.rendering import reply_subject
from app.mail.reply_contracts import InboundCandidate
from app.mail.senders import get_sender
from app.mail.threads import conversation_id_of, earlier_message_ids
from app.outreach.models import Mailbox, OutreachMessage

# Prefix that marks a generated Message-ID as simulated when someone reads the stored row.
_SIMULATED_ID_PREFIX: Final = "sim"


class SimulationNotAllowedError(Exception):
    """The active sender is not the MockSender, so a reply must not be simulated."""


class SimulationTargetNotFoundError(Exception):
    """The Outbox email to reply to does not exist, or it belongs to no thread."""


def require_mock_sender(db: Session, message: OutreachMessage) -> None:
    """Allow simulation only while `get_sender` hands out the MockSender (M6-A1 decision 1).

    The check asks the same function the send pipeline uses, so it stays correct when M7 makes
    `get_sender` return a Graph sender.

    Raises:
        SimulationNotAllowedError: The sender for this queue row is not a MockSender.
    """
    if not isinstance(get_sender(db, message), MockSender):
        raise SimulationNotAllowedError(
            "Replies can only be simulated while the mock sender is active"
        )


def _references_up_to(thread: MailThread, replied_to_id: str) -> tuple[str, ...]:
    """The thread's Message-IDs from the first email up to and including the one replied to."""
    earlier = earlier_message_ids(thread)
    if replied_to_id not in earlier:
        # Defensive: the copy's id is always recorded in its thread by MockSender.
        return (replied_to_id,)
    return earlier[: earlier.index(replied_to_id) + 1]


def build_simulated_candidate(
    db: Session, outbox_message_id: uuid.UUID, body: str, subject: str | None = None
) -> InboundCandidate:
    """The reply a prospect would send to one stored email, ready for `ingest_candidate`.

    The sender is the original recipient. In-Reply-To names the chosen email and References
    lists the thread up to it, as a real mail client writes them. The Message-ID is random on
    every call (M6-A1 decision 2), so the same email can receive several simulated replies.

    Args:
        db: Open session; nothing is written.
        outbox_message_id: The `OutboxMessage` being answered.
        body: The reply text.
        subject: Reply subject; defaults to "Re: " plus the email's subject.

    Raises:
        SimulationTargetNotFoundError: No such Outbox email, or its queue row has no thread.
        SimulationNotAllowedError: The sender is not the MockSender.
    """
    copy = db.get(OutboxMessage, outbox_message_id)
    if copy is None:
        raise SimulationTargetNotFoundError("Outbox email not found")
    queue_row = db.get(OutreachMessage, copy.outreach_message_id)
    mailbox = None if queue_row is None else db.get(Mailbox, queue_row.mailbox_id)
    # The copy cascades from its queue row and the mailbox is RESTRICT, so both normally exist.
    if queue_row is None or mailbox is None or queue_row.thread_id is None:
        raise SimulationTargetNotFoundError("Outbox email has no thread to reply in")
    require_mock_sender(db, queue_row)
    thread = db.get(MailThread, queue_row.thread_id)
    if thread is None:
        raise SimulationTargetNotFoundError("Outbox email has no thread to reply in")

    domain = mailbox.address.rpartition("@")[2] or "localhost"
    return InboundCandidate(
        mailbox_id=mailbox.id,
        internet_message_id=f"<{_SIMULATED_ID_PREFIX}-{uuid.uuid4()}@{domain}>",
        from_address=copy.to_address,
        subject=subject if subject is not None else reply_subject(copy.subject),
        body_text=body,
        received_at=now(),
        in_reply_to=copy.internet_message_id,
        references=_references_up_to(thread, copy.internet_message_id),
        conversation_id=conversation_id_of(thread.id),
        match_token=thread.match_token,
        is_simulated=True,
    )
