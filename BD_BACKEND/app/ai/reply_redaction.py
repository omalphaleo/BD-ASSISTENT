"""Prepares a reply's text for the AI: quoted history and signature out, contact details masked.

Needed so the reply classifier sees only what the prospect newly wrote and never an email
address, phone number or LinkedIn URL (ai-adapter rule, D-062; approved M6-A4 decisions 1 and 7).
classify_reply() calls prepare_reply_text() on every reply before anything leaves the app.
"""

import re
from typing import Final

from app.ai.payloads import redact_contact_details

# A reply longer than this is cut after redaction: the intent is nearly always at the start, and
# it bounds token cost (approved M6-A4 decision 7). Not an admin setting by design.
MAX_REPLY_CHARS: Final = 2000

_FLAGS = re.MULTILINE | re.IGNORECASE
# Lines where quoted history or a signature begins: everything from the earliest one is dropped.
_CUT_MARKERS: Final = (
    re.compile(r"^[ \t]*-{2,}[ \t]*original message[ \t]*-{2,}[ \t]*$", _FLAGS),
    # "On Mon, 3 Dec 2026, Jo <jo@x.com> wrote:", which mail clients may wrap onto two lines.
    re.compile(r"^[ \t]*On [^\n]{0,200}(?:\n[^\n]{0,200})?\bwrote:[ \t]*$", _FLAGS),
    # An Outlook-style header block: "From: ..." followed by Sent:/Date:/To:.
    re.compile(r"^[ \t]*(?:from|de):[^\n]*\n[ \t]*(?:sent|date|to|envoyé):", _FLAGS),
    re.compile(r"^--[ \t]*$", _FLAGS),  # the standard signature delimiter
    re.compile(r"^[ \t]*sent from my\b", _FLAGS),
    re.compile(r"^[ \t]*get outlook for\b", _FLAGS),
)
_QUOTED_LINE: Final = re.compile(r"^[ \t]*>.*(?:\n|$)", re.MULTILINE)
_BLANK_RUNS: Final = re.compile(r"\n{3,}")


def _strip_history_and_signature(text: str) -> str:
    """Cut at the earliest quote or signature marker, then drop lines quoted with ">"."""
    cut = len(text)
    for marker in _CUT_MARKERS:
        found = marker.search(text)
        if found is not None:
            cut = min(cut, found.start())
    kept = _QUOTED_LINE.sub("", text[:cut])  # keeps inline answers written between quoted lines
    return _BLANK_RUNS.sub("\n\n", kept).strip()


def prepare_reply_text(text: str) -> str:
    """Return the text that may be sent to the AI for one reply.

    Quoted history and the signature are removed, then every email address, phone number and
    LinkedIn URL is masked, then the text is cut to MAX_REPLY_CHARS. When stripping leaves
    nothing (the heuristics cut a reply that was all quote), the whole text is used instead, still
    masked, so the AI is never asked about an empty message when the reply had words.

    Args:
        text: the reply body as received.

    Returns:
        The masked, shortened text; an empty string only when `text` itself is blank.
    """
    stripped = _strip_history_and_signature(text)
    if not stripped:
        stripped = _BLANK_RUNS.sub("\n\n", text).strip()
    masked, _removed = redact_contact_details(stripped)
    return masked[:MAX_REPLY_CHARS]
