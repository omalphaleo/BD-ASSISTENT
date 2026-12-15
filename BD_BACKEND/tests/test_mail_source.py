"""Tests of the mail source selector and the mock source (M6-A1).

Needed because the poller relies on `get_mail_source` returning something that satisfies the
MailSource contract, and on the mock source never reporting mail (simulated replies are injected,
not polled). No database is used: the mailbox is built in memory and never saved.
"""

import uuid

from app.mail.mock_source import MockMailSource
from app.mail.source import get_mail_source
from app.outreach.models import Mailbox


def _unsaved_mailbox() -> Mailbox:
    """A synthetic mailbox that is never added to a session."""
    return Mailbox(id=uuid.uuid4(), address="rep@alphaleo.example", is_active=True)


def test_mock_source_polls_an_empty_inbox() -> None:
    """Polling the mock source returns no candidates."""
    assert MockMailSource().poll(_unsaved_mailbox()) == []


def test_selector_returns_the_mock_source_in_m6() -> None:
    """get_mail_source hands out a MockMailSource for any mailbox (Graph arrives in M7)."""
    # The session is not used by the mock choice, so None stands in for it.
    source = get_mail_source(None, _unsaved_mailbox())  # type: ignore[arg-type]
    assert isinstance(source, MockMailSource)
    assert source.poll(_unsaved_mailbox()) == []
