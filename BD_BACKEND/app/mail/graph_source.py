"""GraphMailSource: reads one mailbox's new Inbox mail through a Graph delta query (M7-A6).

Needed so real replies reach the M6 reply pipeline unchanged: the poller (mail/poller.py) calls
`poll(mailbox)` every 3 minutes and gets `InboundCandidate`s, exactly as it does from the mock.
The delta token is kept per mailbox in `delta_cursors`. The source only writes the cursor to the
poller's session, never commits, so the cursor advances in the same transaction that stores the
replies: a crash or a failed ingest leaves the old cursor and the mail is read again (duplicates
are dropped by the unique Message-ID). Inbox only (M7-D13). Errors are not caught here: the
poll task logs them and the next run retries (T-520 decision 5).
"""

import logging
import uuid
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.clock import now
from app.mail.connection_contracts import GraphTransientError
from app.mail.graph_client import GraphClient, GraphMessage
from app.mail.graph_errors import GraphDeltaResetError
from app.mail.graph_mapping import to_candidate
from app.mail.models import DeltaCursor
from app.mail.reply_contracts import InboundCandidate
from app.outreach.models import Mailbox

__all__ = ["FIRST_SYNC_MARGIN", "MAX_PAGES_PER_POLL", "GraphMailSource"]

logger = logging.getLogger(__name__)

# One poll reads at most this many pages (50 messages each, about 500 mail), so a first sync of a
# busy Inbox never holds the mailbox lock or memory for long; the rest continues on the next poll
# (T-520 decision 4).
MAX_PAGES_PER_POLL: Final = 10
# A new round starts this long before `connected_at`, so mail that arrived while the sign-in was
# finishing, or under a slightly different clock, is not missed (T-520 extra 2).
FIRST_SYNC_MARGIN: Final = timedelta(minutes=5)
# Graph's final link carries this query parameter; a link with a skip token is an unfinished round.
_FINAL_LINK_MARKER: Final = "$deltatoken"


class GraphMailSource:
    """Implements `MailSource` for one mailbox with Microsoft Graph delta queries."""

    def __init__(self, db: Session, client: GraphClient) -> None:
        """Create a source.

        Args:
            db: The poller's session; the cursor is written here and committed by the poller.
            client: A Graph client that authenticates as the polled mailbox.
        """
        self._db = db
        self._client = client

    def poll(self, mailbox: Mailbox) -> list[InboundCandidate]:
        """The mail that arrived in the mailbox's Inbox since the last poll.

        A first poll (no cursor) reads mail received since the mailbox was connected. An expired
        delta token (HTTP 410) clears the cursor and starts that same bounded round again, so a
        resync never walks the whole Inbox and never stores anything the matching would drop.
        Mail sent from the mailbox itself is left out.

        Raises:
            GraphError: Any Graph failure, including GraphAuthError when the mailbox must
                reconnect; the cursor is then unchanged.
        """
        cursor = self._cursor(mailbox.id)
        try:
            messages = self._read_round(mailbox, cursor)
        except GraphDeltaResetError:
            logger.info("delta token reset for mailbox %s: resyncing", mailbox.id)
            cursor.delta_token = None
            messages = self._read_round(mailbox, cursor)
        own_address = mailbox.address.lower()
        candidates = (to_candidate(mailbox.id, message) for message in messages)
        return [c for c in candidates if c is not None and c.from_address != own_address]

    def _cursor(self, mailbox_id: uuid.UUID) -> DeltaCursor:
        """The mailbox's cursor row, created empty on the first poll."""
        cursor = self._db.scalars(
            select(DeltaCursor).where(DeltaCursor.mailbox_id == mailbox_id)
        ).one_or_none()
        if cursor is None:
            cursor = DeltaCursor(mailbox_id=mailbox_id)
            self._db.add(cursor)
            self._db.flush()
        return cursor

    @staticmethod
    def _round_start(mailbox: Mailbox) -> datetime | None:
        """Where a new round begins: shortly before the connection, or None if it is unknown.

        An approved mailbox always has `connected_at`; None would be an inconsistent row, and the
        round then reads without a time filter, which is slower but misses nothing.
        """
        if mailbox.connected_at is None:
            return None
        return mailbox.connected_at - FIRST_SYNC_MARGIN

    def _read_round(self, mailbox: Mailbox, cursor: DeltaCursor) -> list[GraphMessage]:
        """Read pages from the cursor, saving the new position on it, and return the messages.

        Stops after the final page (saving Graph's delta link) or after MAX_PAGES_PER_POLL pages
        (saving the next-page link, so the following poll resumes the same round).

        Raises:
            GraphDeltaResetError: The saved link has expired.
            GraphTransientError: Graph returned a page with neither a next nor a delta link.
        """
        link = cursor.delta_token
        # A round that ends now completed a full sync when it began without a delta link.
        began_full = link is None or _FINAL_LINK_MARKER not in link
        since = self._round_start(mailbox) if link is None else None
        messages: list[GraphMessage] = []
        for _ in range(MAX_PAGES_PER_POLL):
            page = self._client.delta_messages(link, since=since)
            since = None  # only the first request of a round carries the time filter
            messages.extend(page.messages)
            if page.next_link is not None:
                link = page.next_link
                continue
            if page.delta_link is None:
                raise GraphTransientError("malformed_response")
            cursor.delta_token = page.delta_link
            if began_full:
                cursor.last_full_sync_at = now()
            return messages
        cursor.delta_token = link  # page cap reached: resume here on the next poll
        return messages
