"""Tests of the mail source selector and the mock source (M6-A1, graph choice added in M7-A6).

Needed because the poller relies on `get_mail_source` returning something that satisfies the
MailSource contract, on the mock source never reporting mail (simulated replies are injected,
not polled), and on graph mode reading only approved mailboxes. No database is used: the mailbox
is built in memory and never saved.
"""

import uuid

import pytest

from app.mail import source as source_module
from app.mail.graph_source import GraphMailSource
from app.mail.mock_source import MockMailSource
from app.mail.source import get_mail_source
from app.outreach.models import Mailbox, MailboxConnectionStatus


def _unsaved_mailbox() -> Mailbox:
    """A synthetic mailbox that is never added to a session."""
    return Mailbox(id=uuid.uuid4(), address="rep@alphaleo.example", is_active=True)


def test_mock_source_polls_an_empty_inbox() -> None:
    """Polling the mock source returns no candidates."""
    assert MockMailSource().poll(_unsaved_mailbox()) == []


def test_selector_returns_the_mock_source_in_mock_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """MAIL_PROVIDER=mock: get_mail_source hands out a MockMailSource for any mailbox."""
    monkeypatch.setattr(source_module, "graph_enabled", lambda: False)
    # The session is not used by the mock choice, so None stands in for it.
    source = get_mail_source(None, _unsaved_mailbox())  # type: ignore[arg-type]
    assert isinstance(source, MockMailSource)
    assert source.poll(_unsaved_mailbox()) == []


def test_selector_returns_the_graph_source_for_an_approved_mailbox(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MAIL_PROVIDER=graph and an approved mailbox: the GraphMailSource (T-520 decision 2)."""
    monkeypatch.setattr(source_module, "graph_enabled", lambda: True)
    monkeypatch.setattr(source_module, "client_for_mailbox", lambda _mailbox_id: None)
    mailbox = _unsaved_mailbox()
    mailbox.connection_status = MailboxConnectionStatus.APPROVED
    assert isinstance(get_mail_source(None, mailbox), GraphMailSource)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "status",
    [
        MailboxConnectionStatus.NOT_CONNECTED,
        MailboxConnectionStatus.PENDING_APPROVAL,
        MailboxConnectionStatus.REJECTED,
        MailboxConnectionStatus.REVOKED,
    ],
)
def test_selector_gives_a_mailbox_that_is_not_approved_the_empty_source(
    monkeypatch: pytest.MonkeyPatch, status: MailboxConnectionStatus
) -> None:
    """MAIL_PROVIDER=graph and a mailbox that is not approved: nothing is read from Microsoft."""
    monkeypatch.setattr(source_module, "graph_enabled", lambda: True)
    mailbox = _unsaved_mailbox()
    mailbox.connection_status = status
    source = get_mail_source(None, mailbox)  # type: ignore[arg-type]
    assert isinstance(source, MockMailSource)
