"""Build the final email (HTML and plain text, headers, thread ids) from an approved draft (M5-A6).

Needed because the draft stored by M4 is plain text with the fixed signature and footer already
inside it (the composer inserts them), and the Sender contract wants a finished HTML and text
email with threading identifiers and the Unsubscribe button (D-079). The send path
(senders.deliver_message) and the Outbox preview both depend on it. Pure functions: no database,
no clock, no network, so every rule is unit-tested alone.

Rules (M5-A6 plan, decisions 2 to 5):
- The footer is NOT added here: it is part of the stored body. Only the Unsubscribe mailto button
  and its plain-text twin are appended (D-079). No List-Unsubscribe header (Graph cannot set it).
- Follow-ups carry "Re: <first subject>" without stacking "Re:" (decision 2).
- The Message-ID is derived from the queue row id on the mailbox's domain, so a retry after a
  crash produces the same id (decision 3).
"""

import html
import uuid
from collections.abc import Sequence
from typing import Final

from app.mail.contracts import EmailAttachment, RenderedEmail

UNSUBSCRIBE_SUBJECT: Final = "Unsubscribe"
_UNRESERVED: Final = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
REPLY_PREFIX: Final = "Re: "
# Header that links a reply to its thread when In-Reply-To is lost (D-016, reply matching rule 13).
MATCH_HEADER: Final = "X-Alphaleo-Match"
# Fixed namespace so uuid5 gives the same Message-ID for the same queue row, whatever the process.
_MESSAGE_ID_NAMESPACE: Final = uuid.UUID("6f1d3f4e-5a0b-4c53-9a63-0b7d2c1e8a10")
# Blocks (paragraphs) of the stored body are separated by a blank line (campaigns' composer).
_PARAGRAPH_SEPARATOR: Final = "\n\n"
_BUTTON_STYLE: Final = (
    "display:inline-block;padding:6px 12px;border:1px solid #6b7280;border-radius:4px;"
    "color:#374151;text-decoration:none;font-size:13px"
)
_BODY_STYLE: Final = "font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.5"


def _percent_encode(text: str, keep: str = "") -> str:
    """Percent-encode every byte except the RFC 3986 unreserved characters and `keep`.

    Written here (not urllib.parse.quote) because the M5 guard bans every urllib import under
    app/mail, so that "nothing leaves the machine" can be checked by a plain import scan.
    """
    allowed = _UNRESERVED + keep
    return "".join(
        char if char in allowed else "".join(f"%{byte:02X}" for byte in char.encode("utf-8"))
        for char in text
    )


def message_id_for(outreach_message_id: uuid.UUID, mailbox_address: str) -> str:
    """The RFC 5322 Message-ID of a queue row, on the sending mailbox's domain.

    Repeatable on purpose: sending the same row twice yields the same id, which the unique
    `outbox_messages.internet_message_id` turns into "already sent" (decision 3).
    """
    domain = mailbox_address.rpartition("@")[2] or "localhost"
    token = uuid.uuid5(_MESSAGE_ID_NAMESPACE, str(outreach_message_id))
    return f"<{token}@{domain}>"


def reply_subject(first_subject: str) -> str:
    """Subject of a follow-up: "Re: " plus the first subject, never "Re: Re: " (decision 2)."""
    subject = " ".join(first_subject.split())
    if subject.lower().startswith(REPLY_PREFIX.strip().lower()):
        return subject
    return f"{REPLY_PREFIX}{subject}"


def unsubscribe_mailto(mailbox_address: str, recipient_address: str) -> str:
    """The pre-filled unsubscribe email: to the rep's mailbox, subject "Unsubscribe", the
    recipient's address in the body (D-079, D-080). Percent-encoded so it is safe in a URL.
    """
    subject = _percent_encode(UNSUBSCRIBE_SUBJECT)
    body = _percent_encode(recipient_address)
    return f"mailto:{_percent_encode(mailbox_address, keep='@')}?subject={subject}&body={body}"


def render_html(body_text: str, mailto: str) -> str:
    """HTML version of the plain body plus the Unsubscribe button.

    Every character of the body is escaped (lead and AI text is never trusted as markup); the
    only link is the mailto, with its attribute escaped. No images, scripts or tracking.
    """
    paragraphs = [p for p in body_text.strip().split(_PARAGRAPH_SEPARATOR) if p.strip()]
    rendered = [f"<p>{html.escape(p.strip()).replace(chr(10), '<br>')}</p>" for p in paragraphs]
    href = html.escape(mailto, quote=True)
    button = f'<p><a href="{href}" style="{_BUTTON_STYLE}">Unsubscribe</a></p>'
    return f'<div style="{_BODY_STYLE}">{"".join(rendered)}{button}</div>'


def render_text(body_text: str, mailto: str) -> str:
    """Plain-text version: the stored body plus the same unsubscribe mailto as a line."""
    return f"{body_text.strip()}{_PARAGRAPH_SEPARATOR}Unsubscribe: {mailto}"


def build_email(  # noqa: PLR0913 - one flat call keeps the rendering free of database types
    *,
    mailbox_id: uuid.UUID,
    mailbox_address: str,
    to_address: str,
    subject: str,
    body_text: str,
    message_id: str,
    match_token: str,
    conversation_id: str,
    earlier_message_ids: Sequence[str] = (),
    attachments: Sequence[EmailAttachment] = (),
) -> RenderedEmail:
    """Assemble the finished email for the Sender contract.

    Args:
        mailbox_id: The sending mailbox.
        mailbox_address: Its address (the unsubscribe mailto points here).
        to_address: The exact recipient address.
        subject: The final subject (already "Re: ..." for a follow-up).
        body_text: The stored draft body, signature and footer included.
        message_id: This email's Message-ID.
        match_token: The thread's custom-header value.
        conversation_id: Groups the three steps of one sequence.
        earlier_message_ids: Message-IDs already in the thread, oldest first; empty for step 1.
        attachments: Files to send with the email (step 1 only, T-218).
    """
    mailto = unsubscribe_mailto(mailbox_address, to_address)
    earlier = tuple(earlier_message_ids)
    return RenderedEmail(
        mailbox_id=mailbox_id,
        to_address=to_address,
        subject=subject,
        html_body=render_html(body_text, mailto),
        text_body=render_text(body_text, mailto),
        message_id=message_id,
        in_reply_to=earlier[-1] if earlier else None,
        references=earlier,
        match_token=match_token,
        conversation_id=conversation_id,
        attachments=tuple(attachments),
    )
