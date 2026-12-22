"""The Sender seam between outreach and mail: what an email is and how it is handed over.

Needed so the send pipeline (outreach) can transmit an email without knowing whether the mock
Outbox sender (M5) or Microsoft Graph (M7) does it; outreach imports only this file from mail.
Both senders must implement Sender, and the rendered email and its result are plain frozen
data, so a contract test written in M7 can run against the mock too. Frozen after M5-A0.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class EmailAttachment:
    """One file sent with an email (T-218): its display name, type, bytes and SHA-256 hash."""

    filename: str
    content_type: str
    content: bytes
    sha256: str


@dataclass(frozen=True)
class RenderedEmail:
    """One finished email, ready to transmit (HTML and plain text, headers and thread ids).

    Attributes:
        mailbox_id: The sending mailbox (a row of `mailboxes`).
        to_address: The exact recipient address (opt-outs are per address, D-066).
        subject: Subject line; follow-ups reuse the thread's subject.
        html_body: HTML body with the footer, whose "Unsubscribe" word is the opt-out mailto link
            (D-079, T-655).
        text_body: Plain-text alternative of the same content.
        message_id: The RFC 5322 Message-ID this email is sent with.
        in_reply_to: Message-ID of the previous email in the thread, None for step 1.
        references: Message-IDs of the earlier emails of the thread, oldest first.
        match_token: Value of the custom header that links a reply to its thread (D-016).
        conversation_id: Identifier that groups the three steps of one sequence.
        attachments: Files carried by the email: the campaign's files on step 1, none on
            follow-ups (T-218). Defaults to none so existing callers are unchanged.
    """

    mailbox_id: uuid.UUID
    to_address: str
    subject: str
    html_body: str
    text_body: str
    message_id: str
    in_reply_to: str | None
    references: tuple[str, ...]
    match_token: str
    conversation_id: str
    attachments: tuple[EmailAttachment, ...] = ()


@dataclass(frozen=True)
class SendResult:
    """What a sender reports after an email was handed over.

    Attributes:
        message_id: The Message-ID the email went out with.
        conversation_id: The conversation the email belongs to.
        sent_at: UTC time of the hand-over, taken from `core.clock.now()` by the sender.
    """

    message_id: str
    conversation_id: str
    sent_at: datetime


class Sender(Protocol):
    """Transmits rendered emails; implemented by the MockSender now and by Graph in M7."""

    def send(self, email: RenderedEmail) -> SendResult:
        """Send the first email of a sequence as a new conversation.

        Raises:
            Exception: Implementations raise their own technical-failure errors; the send
                pipeline treats any of them as a retryable failure (D-097).
        """
        ...

    def reply_in_thread(self, email: RenderedEmail) -> SendResult:
        """Send a follow-up as a reply in the existing conversation (steps 2 and 3).

        The email carries `in_reply_to` and `references`; implementations keep the thread.

        Raises:
            Exception: As for `send`.
        """
        ...
