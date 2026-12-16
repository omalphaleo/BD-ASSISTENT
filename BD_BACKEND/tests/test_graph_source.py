"""Tests for mail/graph_source.py: the Graph delta source feeding the M6 poller (M7-A6).

Needed to prove delta polling reads only new mail, the cursor advances only with the poller's
commit, a page cap resumes, an expired token resyncs from the connection time, unmatched mail is
dropped unstored (D-016), and errors leave the cursor alone. Microsoft is an httpx.MockTransport
answering with synthetic JSON (tests/fixtures/graph/a6_*.json); the database is real PostgreSQL.
"""

import json
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from factories.mail import SentSequence, make_sent_sequence
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.clock import now
from app.mail import graph_source
from app.mail.connection_contracts import GraphAuthError, GraphTransientError
from app.mail.graph_client import GraphClient
from app.mail.graph_source import FIRST_SYNC_MARGIN, GraphMailSource
from app.mail.models import DeltaCursor, InboundMessage
from app.mail.poller import poll_mailbox
from app.outreach.models import Mailbox, MailboxConnectionStatus

FIXTURES = Path(__file__).parent / "fixtures" / "graph"
OLD_DELTA_LINK = (
    "https://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages/delta?$deltatoken=old"
)

Handler = Callable[[httpx.Request], httpx.Response]


def _fixture(name: str, match_token: str = "unused") -> httpx.Response:
    """A mock Microsoft answer from an a6 fixture, with the reply's match token filled in."""
    text = (FIXTURES / name).read_text(encoding="utf-8").replace("MATCH_TOKEN", match_token)
    return httpx.Response(200, json=json.loads(text))


def _client(handler: Handler) -> GraphClient:
    """A GraphClient on a mock Microsoft; the token provider is a constant fake."""
    return GraphClient(
        lambda *, force_refresh=False: "synthetic-access-token",
        http=httpx.Client(transport=httpx.MockTransport(handler)),
    )


def _inbox(match_token: str, seen: list[httpx.Request]) -> Handler:
    """A mock Inbox: page 1 (a reply and a newsletter), then the final page; records requests."""

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if "skiptoken" in str(request.url):
            return _fixture("a6_delta_final.json")
        return _fixture("a6_delta_page1.json", match_token)

    return handler


def _mailbox(db: Session, sequence: SentSequence) -> Mailbox:
    """The sequence's mailbox, approved, connected a day ago (a polled mailbox)."""
    mailbox = db.get(Mailbox, sequence.thread.mailbox_id)
    assert mailbox is not None
    mailbox.connection_status = MailboxConnectionStatus.APPROVED
    mailbox.connected_at = now() - timedelta(days=1)
    db.flush()
    return mailbox


def _cursor(db: Session, mailbox: Mailbox) -> DeltaCursor | None:
    """The mailbox's stored cursor, if any."""
    db.refresh(mailbox)
    return db.scalars(select(DeltaCursor).where(DeltaCursor.mailbox_id == mailbox.id)).one_or_none()


def _stored(db: Session) -> int:
    """Number of stored inbound messages."""
    return db.scalar(select(func.count()).select_from(InboundMessage)) or 0


def test_first_poll_stores_the_reply_drops_the_rest_and_saves_the_cursor(
    db_session: Session,
) -> None:
    """A first poll reads since the connection, stores only the matched reply, saves the cursor."""
    sequence = make_sent_sequence(db_session)
    mailbox = _mailbox(db_session, sequence)
    seen: list[httpx.Request] = []
    source = GraphMailSource(db_session, _client(_inbox(sequence.thread.match_token, seen)))

    result = poll_mailbox(db_session, mailbox, source)

    assert (result.stored, result.unmatched) == (1, 1)
    assert _stored(db_session) == 1  # the newsletter left no row
    stored = db_session.scalars(select(InboundMessage)).one()
    assert stored.thread_id == sequence.thread.id
    assert stored.from_address == "prospect@prospect.example"
    first = seen[0]
    expected_since = (mailbox.connected_at - FIRST_SYNC_MARGIN).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert first.url.params["$filter"] == f"receivedDateTime ge {expected_since}"
    assert 'outlook.body-content-type="text"' in first.headers["Prefer"]
    cursor = _cursor(db_session, mailbox)
    assert cursor is not None and "deltatoken=a6-delta-1" in (cursor.delta_token or "")
    assert cursor.last_full_sync_at is not None


def test_next_poll_continues_from_the_saved_delta_link(db_session: Session) -> None:
    """With a cursor, the poll calls the stored link as it is (no new filter) and reads nothing."""
    sequence = make_sent_sequence(db_session)
    mailbox = _mailbox(db_session, sequence)
    first_seen: list[httpx.Request] = []
    poll_mailbox(
        db_session,
        mailbox,
        GraphMailSource(db_session, _client(_inbox(sequence.thread.match_token, first_seen))),
    )
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _fixture("a6_delta_final.json")

    result = poll_mailbox(db_session, mailbox, GraphMailSource(db_session, _client(handler)))

    assert result.stored == 0
    assert len(seen) == 1 and "deltatoken=a6-delta-1" in str(seen[0].url)
    assert "$filter" not in seen[0].url.params
    assert _stored(db_session) == 1


def test_page_cap_saves_the_next_link_and_the_next_poll_resumes(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After the page cap the cursor holds the next-page link; the next poll finishes the round."""
    monkeypatch.setattr(graph_source, "MAX_PAGES_PER_POLL", 1)
    sequence = make_sent_sequence(db_session)
    mailbox = _mailbox(db_session, sequence)
    seen: list[httpx.Request] = []
    source = GraphMailSource(db_session, _client(_inbox(sequence.thread.match_token, seen)))

    first = poll_mailbox(db_session, mailbox, source)
    cursor = _cursor(db_session, mailbox)
    assert first.stored == 1
    assert cursor is not None and "skiptoken=a6-skip" in (cursor.delta_token or "")
    assert cursor.last_full_sync_at is None  # the round is not finished yet

    poll_mailbox(db_session, mailbox, source)
    cursor = _cursor(db_session, mailbox)
    assert cursor is not None and "deltatoken=a6-delta-1" in (cursor.delta_token or "")
    assert cursor.last_full_sync_at is not None
    assert "skiptoken" in str(seen[1].url)


def test_expired_token_resyncs_from_the_connection_time(db_session: Session) -> None:
    """HTTP 410 clears the cursor and restarts a filtered round; the reply is still stored once."""
    sequence = make_sent_sequence(db_session)
    mailbox = _mailbox(db_session, sequence)
    db_session.add(DeltaCursor(mailbox_id=mailbox.id, delta_token=OLD_DELTA_LINK))
    db_session.flush()
    seen: list[httpx.Request] = []
    inbox = _inbox(sequence.thread.match_token, seen)

    def handler(request: httpx.Request) -> httpx.Response:
        if "deltatoken=old" in str(request.url):
            seen.append(request)
            return httpx.Response(410, json={"error": {"code": "syncStateNotFound"}})
        return inbox(request)

    result = poll_mailbox(db_session, mailbox, GraphMailSource(db_session, _client(handler)))

    assert result.stored == 1
    assert "deltatoken=old" in str(seen[0].url)
    assert "$filter" in seen[1].url.params  # the restarted round is bounded again
    cursor = _cursor(db_session, mailbox)
    assert cursor is not None and "deltatoken=a6-delta-1" in (cursor.delta_token or "")


def test_a_failed_poll_leaves_the_cursor_unchanged(db_session: Session) -> None:
    """A Graph auth error propagates (T-520 decision 5) and no cursor position is saved."""
    sequence = make_sent_sequence(db_session)
    mailbox = _mailbox(db_session, sequence)
    source = GraphMailSource(
        db_session, _client(lambda request: httpx.Response(403, json={"error": {"code": "x"}}))
    )
    with pytest.raises(GraphAuthError):
        source.poll(mailbox)
    cursor = _cursor(db_session, mailbox)
    assert cursor is None or cursor.delta_token is None


def test_a_page_without_any_link_is_a_transient_error(db_session: Session) -> None:
    """Graph answering with neither next nor delta link must not be saved as a cursor."""
    sequence = make_sent_sequence(db_session)
    mailbox = _mailbox(db_session, sequence)
    source = GraphMailSource(
        db_session, _client(lambda request: httpx.Response(200, json={"value": []}))
    )
    with pytest.raises(GraphTransientError):
        source.poll(mailbox)
    cursor = _cursor(db_session, mailbox)
    assert cursor is None or cursor.delta_token is None


def test_mail_from_the_mailbox_itself_is_left_out(db_session: Session) -> None:
    """A message whose sender is the polled mailbox's own address never becomes a candidate."""
    sequence = make_sent_sequence(db_session)
    mailbox = _mailbox(db_session, sequence)
    body = {
        "@odata.deltaLink": "https://graph.microsoft.com/v1.0/x?$deltatoken=t",
        "value": [
            {
                "id": "AAMkOwn-1=",
                "internetMessageId": "<own-1@mailbox.example>",
                "isDraft": False,
                "receivedDateTime": "2026-12-15T10:00:00Z",
                "from": {"emailAddress": {"address": mailbox.address.upper()}},
                "body": {"contentType": "text", "content": "sent by us"},
            }
        ],
    }
    source = GraphMailSource(db_session, _client(lambda request: httpx.Response(200, json=body)))
    assert source.poll(mailbox) == []
