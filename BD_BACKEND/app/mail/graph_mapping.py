"""Turns one Graph inbox message into an InboundCandidate (M7-A6).

Needed so the Graph source and the M6 reply pipeline stay apart: the pipeline only knows
`InboundCandidate`, and this file is the one place that knows where Graph keeps the Message-ID,
the thread headers and the plain-text body. `GraphMailSource` calls `to_candidate` for every
message of a delta page; matching, storing and dropping happen later, in `mail/inbound.py`.
"""

import uuid

from app.mail.graph_client import GraphMessage
from app.mail.rendering import MATCH_HEADER
from app.mail.reply_contracts import InboundCandidate

__all__ = ["to_candidate"]

_IN_REPLY_TO_HEADER = "in-reply-to"
_REFERENCES_HEADER = "references"


def _header(message: GraphMessage, name: str) -> str | None:
    """The first value of an internet header, looked up ignoring case (None if absent or blank)."""
    wanted = name.lower()
    for header_name, value in message.headers:
        if header_name.lower() == wanted and value.strip():
            return value.strip()
    return None


def to_candidate(mailbox_id: uuid.UUID, message: GraphMessage) -> InboundCandidate | None:
    """Map one Graph message, or None when it cannot be a reply the pipeline could use.

    Dropped here: drafts, and messages Graph reported without a Message-ID, a sender address or a
    received time (none of them can be matched or stored). The body is the plain text Graph
    returns because the delta request asks for it (T-520 decision 3). Thread headers are mapped
    only when Graph returned them (T-520 decision 6); otherwise matching falls back to the
    conversation id.

    Args:
        mailbox_id: The mailbox that was polled.
        message: A message from a delta page.

    Returns:
        The candidate, or None.
    """
    if (
        message.is_draft
        or not message.internet_message_id
        or not message.from_address
        or message.received_at is None
    ):
        return None
    references = _header(message, _REFERENCES_HEADER)
    return InboundCandidate(
        mailbox_id=mailbox_id,
        internet_message_id=message.internet_message_id,
        from_address=message.from_address,
        subject=message.subject,
        body_text=message.body_content,
        received_at=message.received_at,
        in_reply_to=_header(message, _IN_REPLY_TO_HEADER),
        references=tuple(references.split()) if references else (),
        conversation_id=message.conversation_id,
        match_token=_header(message, MATCH_HEADER),
    )
