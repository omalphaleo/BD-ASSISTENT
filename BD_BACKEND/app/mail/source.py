"""Choose where a mailbox's inbound mail comes from (M6-A1, Graph source added in M7-A6).

Needed so the poller (M6-A6) has one call, `get_mail_source`, and never knows which source it
reads: the mock in mock mode, the Microsoft Graph source when MAIL_PROVIDER=graph, so the rest of
the reply pipeline does not change. Mirrors `senders.get_sender` on the sending side.
"""

from sqlalchemy.orm import Session

from app.mail.connection_contracts import MailboxConnectionStatus, graph_enabled
from app.mail.graph_source import GraphMailSource
from app.mail.graph_tokens import client_for_mailbox
from app.mail.mock_source import MockMailSource
from app.mail.reply_contracts import MailSource
from app.outreach.models import Mailbox


def get_mail_source(db: Session, mailbox: Mailbox) -> MailSource:
    """The inbound source for this mailbox.

    Mock mode: the MockMailSource (nothing changes). Graph mode: the GraphMailSource for an
    approved mailbox only (T-520 decision 2); any other mailbox has no usable token or no
    approval, so it gets the always-empty mock source instead of failing every 3 minutes.
    """
    if not graph_enabled() or mailbox.connection_status is not MailboxConnectionStatus.APPROVED:
        return MockMailSource()
    return GraphMailSource(db, client_for_mailbox(mailbox.id))
