"""GraphInviteSender: delivers the staff invite email through Microsoft Graph (M7-A8).

Needed so "create user" and "resend invite" really email the new colleague their login link and
temporary password (A7 hand-over, T-454): `invites.get_invite_sender` returns it when
MAIL_PROVIDER=graph. The mail goes from the creating admin's own approved mailbox with one
`sendMail` call; invites are staff mail, not prospect outreach, so the D-081 test-recipient list
does not apply (decision M7-D10). The redacted `system_emails` row is stored after the send.
The temporary password exists only inside the rendered body of that one call: it is never put
in an error, a log line or the stored record. Never commits; the caller owns the transaction.
"""

import uuid
from collections.abc import Callable

from sqlalchemy.orm import Session

from app.mail.connection_contracts import GraphPermanentError
from app.mail.graph_client import GraphClient
from app.mail.graph_tokens import client_for_mailbox
from app.mail.invites import (
    INVITE_SUBJECT,
    InviteEmail,
    InviteSendResult,
    render_invite,
    store_invite_record,
)

NO_SENDER_MAILBOX = "no_sender_mailbox"

ClientFactory = Callable[[uuid.UUID], GraphClient]


class GraphInviteSender:
    """Implements `InviteSender` by sending the invite from the admin's mailbox through Graph."""

    def __init__(self, db: Session, client_factory: ClientFactory | None = None) -> None:
        """Create a sender.

        Args:
            db: The session the redacted record is stored in (never committed here).
            client_factory: Builds the GraphClient that acts as a mailbox; defaults to
                `client_for_mailbox`, looked up at call time so tests can replace it.
        """
        self._db = db
        self._client_factory = client_factory

    def send(self, email: InviteEmail) -> InviteSendResult:
        """Send the invite, then store its password-redacted record.

        The record is stored only after Microsoft accepted the mail, so a failed send leaves no
        record (and the caller rolls the user back as well).

        Raises:
            GraphPermanentError: `no_sender_mailbox`, the email names no mailbox (graph mode
                has no system-address fallback; `user_invites` refuses that case earlier).
            GraphError: Any classified Graph failure, including `GraphAuthError` when the
                mailbox has no usable token and must be reconnected.
        """
        if email.mailbox_id is None:
            raise GraphPermanentError(NO_SENDER_MAILBOX)
        html_body, _ = render_invite(email, reveal_password=True)
        # sendMail takes one body, so only the HTML part is transmitted; the stored copy keeps both.
        factory = self._client_factory or client_for_mailbox
        factory(email.mailbox_id).send_mail(
            subject=INVITE_SUBJECT, html_body=html_body, to_address=email.to_address
        )
        return store_invite_record(self._db, email)
