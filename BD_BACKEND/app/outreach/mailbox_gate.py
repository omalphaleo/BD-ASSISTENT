"""The Mailbox Approval Gate rules: only an approved mailbox may be chosen or used to send.

Needed because a Rep's Microsoft connection starts as `pending_approval` and must not send until
an Admin approves it (plan 11.4, T-470). Campaign selection, campaign start (M7-B1) and later the
send path (M7-B2) all ask these two functions, so the rule lives in one place and the server, not a
hidden button, is the access control. The gate applies only while MAIL_PROVIDER=graph; in mock
mode every M5/M6 behaviour is unchanged (T-471 decisions 1 and 4).
"""

from app.mail.connection_contracts import graph_enabled
from app.mail.connection_contracts import is_sendable as is_status_sendable
from app.outreach.models import Mailbox


class MailboxNotApprovedError(Exception):
    """The mailbox has not been approved for sending (pending, rejected, revoked or unconnected)."""


def is_sendable(mailbox: Mailbox) -> bool:
    """True when the mailbox may be chosen for, or send, a campaign.

    Always true in mock mode (the gate is off); in graph mode only `approved` passes.
    """
    if not graph_enabled():
        return True
    return is_status_sendable(mailbox.connection_status)


def require_sendable(mailbox: Mailbox) -> None:
    """Refuse a mailbox that is not approved for sending.

    Raises:
        MailboxNotApprovedError: the gate is on and the mailbox is not `approved`.
    """
    if not is_sendable(mailbox):
        raise MailboxNotApprovedError
