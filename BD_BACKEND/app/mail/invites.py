"""InviteSender: renders and delivers the new-user invite email (A7, decision D1, T-454).

Needed because an admin-created user must receive a login link and a temporary password, and
that mail is between the app and its own staff: it has no prospect, thread, queue row or
unsubscribe footer, so it cannot use the prospect Sender / outbox_messages (frozen after
M5-A0). MockInviteSender stores the email in system_emails and sends nothing; in M7 the
Graph-backed sender is switched on together with GraphSender (get_invite_sender) and sends it
from the creating admin's mailbox. The temporary password goes only into the delivered body:
the copy kept in system_emails has it replaced by a marker (decision D2, security rule 1).
"""

import html
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final, Protocol

from sqlalchemy.orm import Session

from app.core.clock import now
from app.mail.models import SystemEmail, SystemEmailKind

INVITE_SUBJECT: Final = "Your Alphaleo BD account"
# What the stored copy shows in place of the temporary password (decision D2).
PASSWORD_REDACTED: Final = "[temporary password hidden]"


@dataclass(frozen=True)
class InviteEmail:
    """Everything needed to render and send one invite email.

    Attributes:
        mailbox_id: The mailbox the email is sent from (the creating admin's own), or None when
            it is sent from the configured system sender address (T-470).
        from_address: The sender's address, kept as text in the stored record.
        to_address: The new user's email address.
        recipient_name: The new user's display name, or None (the greeting then uses the
            address, D3).
        admin_name: The creating admin's name (or email when they have none), for the body.
        login_url: Where the user signs in (frontend origin + /login).
        temporary_password: The plain one-time password. Excluded from repr so it cannot reach
            a log line through a debug print or an exception message.
        lifetime_hours: How long the temporary password works, stated in the body.
        created_by_id: The admin who triggered the email, for the record.
    """

    mailbox_id: uuid.UUID | None
    from_address: str
    to_address: str
    recipient_name: str | None
    admin_name: str
    login_url: str
    temporary_password: str = field(repr=False)
    lifetime_hours: int
    created_by_id: uuid.UUID


@dataclass(frozen=True)
class InviteSendResult:
    """What a sender reports after an invite was handed over."""

    message_id: str
    sent_at: datetime


class InviteSender(Protocol):
    """Delivers an invite email; the mock stores it, the Graph sender (M7) transmits it."""

    def send(self, email: InviteEmail) -> InviteSendResult:
        """Deliver one invite email.

        Raises:
            Exception: Implementations raise their own technical-failure errors; the caller
                rolls back the whole user creation (or re-invite) when this fails.
        """
        ...


def render_invite(email: InviteEmail, *, reveal_password: bool) -> tuple[str, str]:
    """Build the HTML and plain-text bodies of an invite.

    Args:
        email: The invite data.
        reveal_password: True for the body that is delivered to the user; False for the copy
            that is stored, where the password is replaced by PASSWORD_REDACTED.

    Returns:
        (html_body, text_body). All user-supplied values are HTML-escaped in the HTML body.
    """
    greeting_name = email.recipient_name or email.to_address
    password = email.temporary_password if reveal_password else PASSWORD_REDACTED
    text_body = (
        f"Hi {greeting_name},\n\n"
        f"{email.admin_name} created an Alphaleo BD account for you.\n\n"
        f"Sign in here: {email.login_url}\n"
        f"Email: {email.to_address}\n"
        f"Temporary password: {password}\n\n"
        f"This temporary password works for {email.lifetime_hours} hours. "
        "After you sign in you will be asked to choose your own password.\n\n"
        "If you were not expecting this email, ignore it and tell your admin.\n"
    )
    escaped = {
        "name": html.escape(greeting_name),
        "admin": html.escape(email.admin_name),
        "url": html.escape(email.login_url, quote=True),
        "email": html.escape(email.to_address),
        "password": html.escape(password),
    }
    html_body = (
        f"<p>Hi {escaped['name']},</p>"
        f"<p>{escaped['admin']} created an Alphaleo BD account for you.</p>"
        f'<p>Sign in here: <a href="{escaped["url"]}">{escaped["url"]}</a><br>'
        f"Email: {escaped['email']}<br>"
        f"Temporary password: <code>{escaped['password']}</code></p>"
        f"<p>This temporary password works for {email.lifetime_hours} hours. "
        "After you sign in you will be asked to choose your own password.</p>"
        "<p>If you were not expecting this email, ignore it and tell your admin.</p>"
    )
    return html_body, text_body


def _new_message_id(from_address: str) -> str:
    """A unique RFC 5322 Message-ID on the sending mailbox's domain (random, one per send)."""
    domain = from_address.rpartition("@")[2] or "localhost"
    return f"<{uuid.uuid4()}@{domain}>"


class MockInviteSender:
    """Implements InviteSender by storing the email in system_emails; nothing is transmitted.

    Never commits: the caller commits it together with the user it belongs to, so an invite is
    never recorded for a user that was rolled back. Opens no network connection.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def send(self, email: InviteEmail) -> InviteSendResult:
        """Store the invite with the password redacted and report it as sent."""
        html_body, text_body = render_invite(email, reveal_password=False)
        record = SystemEmail(
            kind=SystemEmailKind.USER_INVITE,
            to_address=email.to_address,
            from_address=email.from_address,
            mailbox_id=email.mailbox_id,
            subject=INVITE_SUBJECT,
            body_html=html_body,
            body_text=text_body,
            internet_message_id=_new_message_id(email.from_address),
            created_by_id=email.created_by_id,
            created_at=now(),
        )
        self._db.add(record)
        self._db.flush()
        return InviteSendResult(message_id=record.internet_message_id, sent_at=record.created_at)


def get_invite_sender(db: Session) -> InviteSender:
    """The invite sender in use: always the mock for now (nothing leaves the machine).

    M7 switches this together with mail.senders.get_sender: when Microsoft Graph delivery is
    on, it returns a Graph-backed sender that transmits the email from the admin's mailbox
    and still stores the redacted record here.
    """
    return MockInviteSender(db)
