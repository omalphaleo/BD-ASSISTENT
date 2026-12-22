"""Record a load of the tracked signature logo as a possible open of a sent email (T-629).

Needed because open tracking (option A) has no separate pixel: the signature logo of each email is
served by `GET /t/o/<token>.png` (open_tracking_api.py), and this module turns one such request
into an `outreach_message_opens` row. It checks the signed token, finds the queue row, and labels
who fetched the image (proxy, bot or other) so reports can leave non-human loads out. Business
logic only: no HTTP, and it never commits (the route owns the transaction).
"""

import uuid
from typing import Final

from sqlalchemy.orm import Session

from app.mail.models import OpenClientKind, OutreachMessageOpen
from app.mail.rendering import verify_open_token
from app.outreach.models import OutreachMessage

# Lower-case fragments of the User-Agent of mail-provider image proxies. These fetch the image
# when the email is delivered (or on behalf of the reader), so they are not proof of a human open.
# Apple Mail Privacy Protection uses an ordinary browser User-Agent and cannot be told apart here.
_PROXY_MARKERS: Final = ("googleimageproxy", "yahoomailproxy", "ggpht.com", "outlookimageproxy")
# Fragments of automated clients: link scanners, crawlers, headless browsers and scripts.
_BOT_MARKERS: Final = (
    "bot",
    "crawler",
    "spider",
    "scanner",
    "preview",
    "headlesschrome",
    "python-requests",
    "curl/",
    "wget/",
    "go-http-client",
)


def classify_client(user_agent: str | None) -> OpenClientKind:
    """Label the client that fetched the logo from its User-Agent header.

    Args:
        user_agent: The raw header value, or None when the client sent none.

    Returns:
        PROXY for a known mail-provider image proxy, BOT for an automated client (a missing
        User-Agent counts as automated, real mail clients always send one), otherwise OTHER.
    """
    if user_agent is None or not user_agent.strip():
        return OpenClientKind.BOT
    lowered = user_agent.lower()
    if any(marker in lowered for marker in _PROXY_MARKERS):
        return OpenClientKind.PROXY
    if any(marker in lowered for marker in _BOT_MARKERS):
        return OpenClientKind.BOT
    return OpenClientKind.OTHER


def record_open(
    db: Session, token: str, secret: str, user_agent: str | None
) -> OutreachMessageOpen | None:
    """Add one open row for the email the token names; do nothing for a bad token.

    Args:
        db: The request's session. The row is added and flushed, never committed.
        token: The path token from the logo address (see rendering.sign_open_token).
        secret: The OPEN_TRACKING_SECRET the token must have been signed with.
        user_agent: The request's User-Agent header, used only to label the client kind; the
            raw value is not stored.

    Returns:
        The new row, or None when the signature is wrong or the queue row no longer exists
        (for example after erase-person, D-099). The caller answers the same way either way.
    """
    message_id: uuid.UUID | None = verify_open_token(token, secret)
    if message_id is None or db.get(OutreachMessage, message_id) is None:
        return None
    opened = OutreachMessageOpen(
        outreach_message_id=message_id, client_kind=classify_client(user_agent)
    )
    db.add(opened)
    db.flush()
    return opened
