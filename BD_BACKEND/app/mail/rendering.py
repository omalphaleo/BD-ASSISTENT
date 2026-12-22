"""Build the final email (HTML and plain text, headers, thread ids) from an approved draft (M5-A6).

Needed because the draft stored by M4 is plain text with the fixed signature and footer already
inside it (the composer inserts them), and the Sender contract wants a finished HTML and text
email with threading identifiers and the Unsubscribe button (D-079). The send path
(senders.deliver_message) and the Outbox preview both depend on it. Pure functions: no database,
no clock, no network, so every rule is unit-tested alone.

T-529: the first whole word "unsubscribe" of the footer paragraph is also a link to the same
mailto, so the footer reads "... click Unsubscribe" with a ready reply. T-655: that text link is
the only visible unsubscribe control; the separate bordered button was removed. A body with no
footer word gets a one-line "Unsubscribe" text link instead, so no email is left without one.
The draft the link opens carries a fixed readable message and no recipient address: the opt-out
is decided from the sender's From address (mail/inbound.py, D-080).

T-523: when the caller passes the company signature data, the signature paragraph of the stored
body (the one before the footer, starting with the rep's name) is replaced by the logo, links
and tagline block from mail/signature.py, in HTML and plain text; the stored draft is not changed.

Rules (M5-A6 plan, decisions 2 to 5):
- The footer is NOT added here: it is part of the stored body. Only the plain-text Unsubscribe
  line is appended (D-079). No List-Unsubscribe header (Graph cannot set it).
- Follow-ups carry "Re: <first subject>" without stacking "Re:" (decision 2).
- The Message-ID is derived from the queue row id on the mailbox's domain, so a retry after a
  crash produces the same id (decision 3).
"""

import html
import re
import uuid
from collections.abc import Sequence
from typing import Final

from app.mail.contracts import EmailAttachment, RenderedEmail
from app.mail.signature import SignatureData, build_signature

UNSUBSCRIBE_SUBJECT: Final = "Unsubscribe"
UNSUBSCRIBE_BODY: Final = "I am not interested. Please unsubscribe me from future emails."
_UNRESERVED: Final = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
REPLY_PREFIX: Final = "Re: "
# Header that links a reply to its thread when In-Reply-To is lost (D-016, reply matching rule 13).
MATCH_HEADER: Final = "X-Alphaleo-Match"
# Fixed namespace so uuid5 gives the same Message-ID for the same queue row, whatever the process.
_MESSAGE_ID_NAMESPACE: Final = uuid.UUID("6f1d3f4e-5a0b-4c53-9a63-0b7d2c1e8a10")
# Blocks (paragraphs) of the stored body are separated by a blank line (campaigns' composer).
_PARAGRAPH_SEPARATOR: Final = "\n\n"
# The opt-out word inside the footer sentence becomes a link (T-529): plain underlined inline text.
_FOOTER_LINK_STYLE: Final = "color:#374151;text-decoration:underline"
_BODY_STYLE: Final = "font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.5"
# The stored body ends "signature, footer" (T-523): the footer is found by its opt-out word.
_FOOTER_WORD: Final = "unsubscribe"
_FOOTER_WORD_PATTERN: Final = re.compile(rf"(?<!\w){_FOOTER_WORD}(?!\w)", re.IGNORECASE)
_MIN_PARAGRAPHS_WITH_SIGNATURE: Final = 2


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


def unsubscribe_mailto(mailbox_address: str) -> str:
    """The pre-filled unsubscribe email: to the rep's mailbox, subject "Unsubscribe" and a fixed
    message (D-079, D-080). Percent-encoded (spaces as %20, never "+") so it is safe in a URL.
    """
    subject = _percent_encode(UNSUBSCRIBE_SUBJECT)
    body = _percent_encode(UNSUBSCRIBE_BODY)
    return f"mailto:{_percent_encode(mailbox_address, keep='@')}?subject={subject}&body={body}"


def _paragraph_html(paragraph: str) -> str:
    """One paragraph of the stored body as escaped HTML (single line breaks become <br>)."""
    return f"<p>{html.escape(paragraph.strip()).replace(chr(10), '<br>')}</p>"


def _footer_html(paragraph: str, href: str) -> str:
    """The footer paragraph as escaped HTML with its first "unsubscribe" turned into a mailto link.

    The paragraph is escaped first and the link added afterwards, so only the word we match can
    become markup; `href` must already be attribute-escaped. Only the first whole-word,
    case-insensitive occurrence is linked, whatever the footer wording (the old "Reply with
    'unsubscribe' to opt out" and the new "To opt out, click Unsubscribe" both work). With no such
    word the paragraph is returned as a normal paragraph, unchanged.
    """
    escaped = html.escape(paragraph.strip()).replace(chr(10), "<br>")
    linked = _FOOTER_WORD_PATTERN.sub(
        lambda match: f'<a href="{href}" style="{_FOOTER_LINK_STYLE}">{match.group(0)}</a>',
        escaped,
        count=1,
    )
    return f"<p>{linked}</p>"


def _paragraphs(body_text: str) -> list[str]:
    """The stored body's paragraphs (blocks separated by a blank line), blanks dropped."""
    return [p for p in body_text.strip().split(_PARAGRAPH_SEPARATOR) if p.strip()]


def _split_around_signature(
    paragraphs: list[str], signature: SignatureData | None
) -> tuple[list[str], str] | None:
    """Split the body into (paragraphs before the signature, the footer) when it has the shape
    "..., signature, footer"; None when it does not (the body is then rendered as stored).

    The shape is: the last paragraph is the footer (it holds "unsubscribe", D-079) and the one
    before it is the signature, whose first line is the rep's name. The name check keeps an
    email without a signature section (or an unusual layout) from losing a real paragraph.
    """
    if signature is None or len(paragraphs) < _MIN_PARAGRAPHS_WITH_SIGNATURE:
        return None
    footer, candidate = paragraphs[-1], paragraphs[-2]
    if _FOOTER_WORD not in footer.lower():
        return None
    if candidate.strip().splitlines()[0].strip() != " ".join(signature.rep_name.split()):
        return None
    return paragraphs[:-2], footer


def render_html(body_text: str, mailto: str, signature: SignatureData | None = None) -> str:
    """HTML version of the plain body, with the footer's "unsubscribe" word as the opt-out link.

    Every character of the body is escaped (lead and AI text is never trusted as markup); the
    only link is the mailto on the first "unsubscribe" word of the footer sentence (T-529), with
    the attribute escaped. There is no separate button (T-655); a body without a footer word gets
    a one-line "Unsubscribe" link so the email always has exactly one. No scripts or tracking.

    When `signature` is given and the body ends "signature, footer", the signature paragraph is
    replaced by the company signature block (logo, bold name and title, links, tagline; T-523),
    built by signature.build_signature with every value escaped. Otherwise the body is rendered
    exactly as stored.
    """
    paragraphs = _paragraphs(body_text)
    href = html.escape(mailto, quote=True)
    split = _split_around_signature(paragraphs, signature)
    if split is None or signature is None:
        rendered = [_paragraph_html(p) for p in paragraphs]
        # The footer is the last paragraph when it holds the opt-out word (D-079); it gets the link.
        if paragraphs and _FOOTER_WORD in paragraphs[-1].lower():
            rendered[-1] = _footer_html(paragraphs[-1], href)
    else:
        before, footer = split
        rendered = [
            *(_paragraph_html(p) for p in before),
            build_signature(signature).html,
            _footer_html(footer, href),
        ]
    if not any(f'href="{href}"' in part for part in rendered):
        # No footer word to link (an unusual body): keep the one required opt-out link (T-655).
        rendered.append(f'<p><a href="{href}" style="{_FOOTER_LINK_STYLE}">Unsubscribe</a></p>')
    return f'<div style="{_BODY_STYLE}">{"".join(rendered)}</div>'

def render_text(body_text: str, mailto: str, signature: SignatureData | None = None) -> str:
    """Plain-text version: the stored body plus the same unsubscribe mailto as a line.

    With a `signature` and a body that ends "signature, footer", the signature paragraph is
    replaced by the plain-text twin of the HTML signature (same lines, full addresses, no logo).
    """
    split = _split_around_signature(_paragraphs(body_text), signature)
    if split is None or signature is None:
        return f"{body_text.strip()}{_PARAGRAPH_SEPARATOR}Unsubscribe: {mailto}"
    before, footer = split
    body = _PARAGRAPH_SEPARATOR.join(
        [*(p.strip() for p in before), build_signature(signature).text, footer.strip()]
    )
    return f"{body}{_PARAGRAPH_SEPARATOR}Unsubscribe: {mailto}"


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
    signature: SignatureData | None = None,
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
        signature: Plain values of the company signature (T-523); None keeps the body as stored.
    """
    mailto = unsubscribe_mailto(mailbox_address)
    earlier = tuple(earlier_message_ids)
    return RenderedEmail(
        mailbox_id=mailbox_id,
        to_address=to_address,
        subject=subject,
        html_body=render_html(body_text, mailto, signature),
        text_body=render_text(body_text, mailto, signature),
        message_id=message_id,
        in_reply_to=earlier[-1] if earlier else None,
        references=earlier,
        match_token=match_token,
        conversation_id=conversation_id,
        attachments=tuple(attachments),
    )
