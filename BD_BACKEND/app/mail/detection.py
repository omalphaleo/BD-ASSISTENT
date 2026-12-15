"""Fixed rules that spot an unsubscribe request or a bounce notice in one inbound email (M6-A3).

Needed so opt-outs and bounces are decided before any AI call (D-080, D-096): they must be fast,
testable and work when the AI is down. Pure functions only: no database, no AI, no clock. The
inbound step (mail/inbound.py) and the bounce intake (mail/bounce_intake.py) call them.
"""

import re
from dataclasses import dataclass
from typing import Final

from app.mail.models import BounceKind
from app.mail.reply_contracts import InboundCandidate

# --- unsubscribe -------------------------------------------------------------------------------

# A short, fixed English list (M6-A3 decision 4). Anything else falls through to the AI classifier.
_UNSUBSCRIBE_PHRASES: Final = (
    re.compile(r"\bunsubscribe\b", re.IGNORECASE),
    re.compile(r"\bremove\s+me\b", re.IGNORECASE),
    re.compile(r"\bstop\s+(?:e-?mail(?:ing)?|contacting|sending)\b", re.IGNORECASE),
    re.compile(r"\bopt(?:\s+me)?\s+out\b", re.IGNORECASE),
)
# A negation just before a phrase in the same sentence cancels it ("please don't unsubscribe me").
_NEGATION: Final = re.compile(
    r"\b(?:not|never|no|don'?t|doesn'?t|won'?t|can'?t|cannot|without)\b", re.IGNORECASE
)
_SENTENCE_END: Final = re.compile(r"[.!?\n]")
_NEGATION_LOOKBACK_CHARS: Final = 40
# Where quoted history starts when the mail client does not prefix it with ">" (Outlook style).
_QUOTE_START: Final = re.compile(
    r"^\s*(?:-{2,}\s*original message\s*-{2,}|from:\s|on .{3,200}wrote:\s*$|_{5,})",
    re.IGNORECASE | re.MULTILINE,
)


@dataclass(frozen=True)
class UnsubscribeSignal:
    """An unsubscribe request found in a reply: which phrase and whether it was in the subject."""

    phrase: str
    in_subject: bool


def strip_quoted_history(text: str) -> str:
    """Return only what the sender wrote: drop ">" lines and everything after a quote header.

    Needed because our own email carries an "Unsubscribe" button text, so a reply quoting it must
    not count as a request to unsubscribe.
    """
    cut = _QUOTE_START.search(text)
    if cut is not None:
        text = text[: cut.start()]
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith(">"))


def _first_unnegated_phrase(text: str) -> str | None:
    """The first unsubscribe phrase in the text that is not negated in its own sentence."""
    for pattern in _UNSUBSCRIBE_PHRASES:
        for match in pattern.finditer(text):
            before = text[max(0, match.start() - _NEGATION_LOOKBACK_CHARS) : match.start()]
            sentence_ends = list(_SENTENCE_END.finditer(before))
            same_sentence = before[sentence_ends[-1].end() :] if sentence_ends else before
            if _NEGATION.search(same_sentence) is None:
                return match.group(0).lower()
    return None


def detect_unsubscribe(candidate: InboundCandidate) -> UnsubscribeSignal | None:
    """Spot a request to stop receiving email in the subject or in the sender's own text.

    Only the sender is ever opted out (M6-A3 decision 2), so addresses named in the body are not
    extracted. The subject is checked first, then the body without its quoted history.
    """
    phrase = _first_unnegated_phrase(candidate.subject)
    if phrase is not None:
        return UnsubscribeSignal(phrase=phrase, in_subject=True)
    phrase = _first_unnegated_phrase(strip_quoted_history(candidate.body_text))
    if phrase is not None:
        return UnsubscribeSignal(phrase=phrase, in_subject=False)
    return None


# --- bounce ------------------------------------------------------------------------------------

_BOUNCE_SENDER: Final = re.compile(r"^(?:mailer-daemon|postmaster)@", re.IGNORECASE)
_BOUNCE_SUBJECT: Final = re.compile(
    r"undeliver|delivery status notification|delivery (?:has )?failed|failure notice"
    r"|returned mail|mail delivery (?:failed|system)|could not be delivered",
    re.IGNORECASE,
)
_DSN_FIELDS: Final = re.compile(
    r"^\s*(?:final-recipient|diagnostic-code|action):", re.IGNORECASE | re.MULTILINE
)
_STATUS_LINE: Final = re.compile(r"status:\s*([245])\.\d{1,3}\.\d{1,3}", re.IGNORECASE)
_STATUS_ANYWHERE: Final = re.compile(r"\b([245])\.\d{1,3}\.\d{1,3}\b")
# Text that says the box is full: temporary by the spec, even when the server writes 5.2.2.
_MAILBOX_FULL: Final = re.compile(
    r"mailbox (?:is )?full|over quota|quota exceeded|insufficient storage", re.IGNORECASE
)
_PERMANENT_TEXT: Final = re.compile(
    r"user unknown|no such user|does not exist|unknown recipient|address rejected"
    r"|recipient not found|invalid recipient",
    re.IGNORECASE,
)
_RECIPIENT_FIELD: Final = re.compile(
    r"(?:final-recipient|original-recipient|x-failed-recipients):\s*(?:rfc822;\s*)?<?([^\s<>;,]+@[^\s<>;,]+)",
    re.IGNORECASE,
)
_ANY_ADDRESS: Final = re.compile(r"[^\s<>;,()\"']+@[^\s<>;,()\"']+\.[a-z]{2,}", re.IGNORECASE)
_MESSAGE_ID_FIELD: Final = re.compile(r"message-id:\s*(<[^<>\s]+>)", re.IGNORECASE)


@dataclass(frozen=True)
class BounceSignal:
    """A bounce notice: permanent or temporary, with the address and Message-ID it names."""

    kind: BounceKind
    bounced_address: str | None
    original_message_id: str | None


def _looks_like_bounce(candidate: InboundCandidate) -> bool:
    """True when the sender, subject or body has the marks of a delivery failure notice."""
    return bool(
        _BOUNCE_SENDER.match(candidate.from_address.strip())
        or _BOUNCE_SUBJECT.search(candidate.subject)
        or _DSN_FIELDS.search(candidate.body_text)
    )


def _bounce_kind(body: str) -> BounceKind | None:
    """Permanent or temporary from the text, or None when the notice does not say."""
    if _MAILBOX_FULL.search(body):
        return BounceKind.TEMPORARY
    status = _STATUS_LINE.search(body) or _STATUS_ANYWHERE.search(body)
    if status is not None:
        return {"5": BounceKind.PERMANENT, "4": BounceKind.TEMPORARY}.get(status.group(1))
    if _PERMANENT_TEXT.search(body):
        return BounceKind.PERMANENT
    return None


def _bounced_address(candidate: InboundCandidate) -> str | None:
    """The failed recipient: a DSN recipient field, else the first other address in the body."""
    field = _RECIPIENT_FIELD.search(candidate.body_text)
    if field is not None:
        return field.group(1).lower()
    sender = candidate.from_address.strip().lower()
    for found in _ANY_ADDRESS.findall(candidate.body_text):
        if found.lower() != sender:
            return found.lower()
    return None


def detect_bounce(candidate: InboundCandidate) -> BounceSignal | None:
    """Recognise a bounce (D-096): a 5.x.x status is permanent, 4.x.x or "mailbox full" temporary.

    A success report (2.x.x) or a failure notice that says nothing about its cause is not
    reported as a bounce, so it follows the ordinary reply path instead of wrongly invalidating
    an address.
    """
    if not _looks_like_bounce(candidate):
        return None
    kind = _bounce_kind(candidate.body_text)
    if kind is None:
        return None
    original = _MESSAGE_ID_FIELD.search(candidate.body_text)
    return BounceSignal(
        kind=kind,
        bounced_address=_bounced_address(candidate),
        original_message_id=original.group(1) if original else None,
    )
