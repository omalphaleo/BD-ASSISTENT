"""Choose where a mailbox's inbound mail comes from (M6-A1).

Needed so the poller (M6-A6) has one call, `get_mail_source`, and never knows which source it
reads. Only the mock exists in M6; M7 adds the Microsoft Graph source here and nowhere else, so
the rest of the reply pipeline does not change. Mirrors `senders.get_sender` on the sending side.
"""

from sqlalchemy.orm import Session

from app.mail.mock_source import MockMailSource
from app.mail.reply_contracts import MailSource
from app.outreach.models import Mailbox


def get_mail_source(db: Session, mailbox: Mailbox) -> MailSource:
    """The inbound source for this mailbox: always the MockMailSource in M6.

    `db` and `mailbox` are unused today; they are part of the signature because M7 chooses the
    Graph source from the mailbox and the sending mode.
    """
    return MockMailSource()
