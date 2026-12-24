"""Connect, disconnect and list a user's own Microsoft mailboxes (M7-A7).

Needed so a Rep or Admin can link their Outlook mailbox to the app and remove it again (plan 13,
T-470, decisions M7-D9 and M7-D12). The thin routes in `connections_api.py` call these functions;
this module joins the pieces built earlier: the single-use state and PKCE verifier
(`oauth_state`), the Microsoft sign-in (`oauth`), the encrypted token store (`token_store`) and
the approval rule `reset_on_reconnect` (`mailbox_approval`). Later transitions (approve, reject,
revoke) belong to the approval service, and the send path already refuses non-approved mailboxes.
No code, state, token or address is ever logged, audited or put in an error message.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.campaigns.models import Campaign
from app.core.clock import now
from app.core.models import User, UserRole
from app.core.permissions import Permission, PermissionDeniedError, has_permission
from app.mail import oauth, oauth_state, token_store
from app.mail.connection_contracts import (
    MailboxEvent,
    MailboxEventPayload,
    delete_mailbox_token,
    graph_enabled,
)
from app.mail.mailbox_approval import queue_mailbox_event, reset_on_reconnect
from app.mail.models import InboundMessage, MailboxToken, MailThread
from app.mail.oauth_state import OAuthFlowError
from app.mail.token_crypto import TokenCryptoError
from app.outreach.mailboxes import MailboxNotFoundError
from app.outreach.models import Mailbox, MailboxConnectionStatus, OutreachMessage

__all__ = [
    "AccountInUseError",
    "ConnectionFlowError",
    "GraphNotEnabledError",
    "MailboxNotConnectedError",
    "MailboxNotFoundError",
    "MailboxOwnedElsewhereError",
    "OwnConnection",
    "TokenStorageError",
    "begin_connect",
    "complete_connect",
    "disconnect",
    "list_own_connections",
    "set_primary",
]

Status = MailboxConnectionStatus


class ConnectionFlowError(Exception):
    """A connect step the service refused, with a fixed reason the callback shows the user.

    The message is only the reason, never input. `OAuthFlowError` (from the sign-in steps) carries
    the same kind of `reason`, so the API treats both alike.

    Attributes:
        reason: A short machine-readable reason (lowercase letters and underscores).
    """

    reason = "connect_failed"

    def __init__(self) -> None:
        super().__init__(self.reason)


class GraphNotEnabledError(ConnectionFlowError):
    """MAIL_PROVIDER is `mock`, so there is no Microsoft connection to make."""

    reason = "graph_not_enabled"


class MailboxOwnedElsewhereError(ConnectionFlowError):
    """The address belongs to another user, or to a shared mailbox a Rep may not claim."""

    reason = "mailbox_owned_elsewhere"


class AccountInUseError(ConnectionFlowError):
    """This Microsoft account is already linked to a different mailbox row (M7-D12)."""

    reason = "account_in_use"


class TokenStorageError(ConnectionFlowError):
    """The refresh token could not be encrypted (no usable key); an operator must fix the key."""

    reason = "token_storage_failed"


class MailboxNotConnectedError(ConnectionFlowError):
    """Only a connected mailbox (pending approval or approved) can be made primary (T-578)."""

    reason = "mailbox_not_connected"


@dataclass(frozen=True)
class OwnConnection:
    """One of the caller's mailboxes with its connection state, for the Mailboxes screen.

    Attributes:
        mailbox: The mailbox row.
        needs_reconnect: True when the mailbox should be connected (pending or approved) but has
            no stored token, so it cannot reach Microsoft until the owner signs in again.
    """

    mailbox: Mailbox
    needs_reconnect: bool


def _require(user: User) -> None:
    """Re-check CONNECT_OWN_MAILBOX inside the service (object-level defence, not only the route).

    Raises:
        PermissionDeniedError: the user may not connect a mailbox.
    """
    if not has_permission(user, Permission.CONNECT_OWN_MAILBOX):
        raise PermissionDeniedError


def begin_connect(db: Session, user: User, session_id: uuid.UUID) -> str:
    """Start a Microsoft sign-in and return the URL to send the browser to.

    Args:
        db: Session; this function commits the stored state.
        user: The signed-in user.
        session_id: The user's current login session, which the callback must come from too.

    Raises:
        PermissionDeniedError: the user may not connect a mailbox.
        GraphNotEnabledError: MAIL_PROVIDER is `mock`.
        TokenStorageError: no encryption key is configured for the PKCE verifier.
    """
    _require(user)
    if not graph_enabled():
        raise GraphNotEnabledError
    try:
        pending = oauth_state.create_state(db, user_id=user.id, session_id=session_id)
    except TokenCryptoError:
        raise TokenStorageError from None
    url = oauth.build_authorize_url(pending.state, pending.code_challenge)
    db.commit()
    return url


def _find_target(db: Session, user: User, verified: oauth.VerifiedMailbox) -> tuple[Mailbox, bool]:
    """Pick (or create) the mailbox row this sign-in belongs to, applying the address rules.

    Rules (M7-D12 and the M7-A7 plan): the verified address is the mailbox address; an existing
    row with that address is linked if the user owns it, or if it has no owner and the user is an
    Admin; another owner's row is refused; a Microsoft account already on a different row is
    refused; otherwise a new row owned by the user is created. Rows are locked so two sign-ins
    cannot claim the same mailbox.

    Returns:
        The mailbox and whether it was newly created.

    Raises:
        AccountInUseError, MailboxOwnedElsewhereError: see above.
    """
    by_address = db.scalars(
        select(Mailbox).where(Mailbox.address == verified.address).with_for_update()
    ).first()
    by_account = db.scalars(
        select(Mailbox)
        .where(Mailbox.microsoft_account_id == verified.microsoft_account_id)
        .with_for_update()
    ).first()
    if by_account is not None and (by_address is None or by_account.id != by_address.id):
        raise AccountInUseError
    if by_address is None:
        mailbox = Mailbox(address=verified.address, owner_id=user.id)
        db.add(mailbox)
        db.flush()
        return mailbox, True
    if by_address.owner_id == user.id:
        return by_address, False
    # A shared mailbox may be claimed by an Admin only; a Rep asks an Admin to assign it first.
    if by_address.owner_id is None and user.role == UserRole.ADMIN:
        by_address.owner_id = user.id
        return by_address, False
    raise MailboxOwnedElsewhereError


def complete_connect(
    db: Session,
    user: User,
    session_id: uuid.UUID,
    *,
    code: str | None,
    state: str | None,
    error: str | None = None,
    ip_address: str | None = None,
) -> Mailbox:
    """Finish a Microsoft sign-in: check the state, verify the account, link and store the token.

    An Admin's mailbox becomes `approved` at once; a Rep's becomes `pending_approval`, except a
    mailbox that is already approved for the same Microsoft account, which stays approved so a
    token repair does not stop sending (plan decision 7). Everything is one transaction.

    Args:
        db: Session; this function commits on success.
        user: The signed-in user who sent the callback.
        session_id: Their current login session.
        code: The authorization code Microsoft sent, if any.
        state: The state Microsoft sent back, if any.
        error: Microsoft's `error` parameter, if the user declined.
        ip_address: Client address for the audit event.

    Returns:
        The connected mailbox.

    Raises:
        PermissionDeniedError: the user may not connect a mailbox.
        GraphNotEnabledError: MAIL_PROVIDER is `mock`.
        OAuthFlowError: the sign-in failed (see `oauth_state` and `oauth` for the reasons).
        MailboxOwnedElsewhereError, AccountInUseError: the address rules refused the mailbox.
        TokenStorageError: the token could not be encrypted.
    """
    _require(user)
    if not graph_enabled():
        raise GraphNotEnabledError
    oauth.check_callback_error(error)
    if not state:
        raise OAuthFlowError("state_invalid")
    if not code:
        raise OAuthFlowError("code_rejected")
    verifier = oauth_state.consume_state(db, state=state, user_id=user.id, session_id=session_id)
    verified = oauth.complete_sign_in(code, verifier)

    mailbox, created = _find_target(db, user, verified)
    # Only an approval for this very Microsoft account survives a reconnect.
    keeps_approval = (
        user.role != UserRole.ADMIN
        and mailbox.connection_status == Status.APPROVED
        and mailbox.microsoft_account_id == verified.microsoft_account_id
    )
    try:
        token_store.save_refresh_token(db, mailbox.id, verified.refresh_token, verified.scope)
    except TokenCryptoError:
        raise TokenStorageError from None
    mailbox.microsoft_account_id = verified.microsoft_account_id
    mailbox.connected_at = now()
    # Reconnecting is also how an admin-deactivated or newly claimed row becomes usable again.
    mailbox.is_active = True
    if not keeps_approval:
        reset_on_reconnect(mailbox, is_admin=user.role == UserRole.ADMIN, user_id=user.id)
    db.flush()
    # Ids and the resulting status only; never the address, code, state or token.
    record(
        db,
        action=AuditAction.MAILBOX_CONNECTED,
        actor_user_id=user.id,
        object_type="mailbox",
        object_id=str(mailbox.id),
        summary={"status": str(mailbox.connection_status), "created": created},
        ip_address=ip_address,
    )
    db.commit()
    if mailbox.connection_status == Status.PENDING_APPROVAL:
        queue_mailbox_event(
            MailboxEventPayload(
                mailbox_id=mailbox.id, event=MailboxEvent.CONNECTED_PENDING, actor_user_id=user.id
            )
        )
    return mailbox


def _has_history(db: Session, mailbox_id: uuid.UUID) -> bool:
    """Whether a campaign, a queued or sent message, or received mail refers to the mailbox.

    Such a row must survive a disconnect: the database refuses to delete it under messages and
    threads, and deleting it would silently detach a campaign from its sender.
    """
    references = (
        Campaign.mailbox_id,
        OutreachMessage.mailbox_id,
        MailThread.mailbox_id,
        InboundMessage.mailbox_id,
    )
    return any(
        db.scalar(select(exists().where(column == mailbox_id))) for column in references
    )


def disconnect(
    db: Session, user: User, mailbox_id: uuid.UUID, *, ip_address: str | None = None
) -> Mailbox:
    """Remove the Microsoft connection of one of the user's own mailboxes (M7-D9).

    Deletes the stored token and clears the connection and approval fields and the Microsoft
    account link. A mailbox that nothing refers to is then removed, so any account can connect
    that address afresh. A mailbox with history stays as a `not_connected` row with its owner:
    a live campaign is not blocked, its queued mail is held by the send-path gate (M7-B2) until
    the mailbox is connected and approved again. A repeat on such a row changes nothing and
    writes no audit row.

    Returns:
        The mailbox as it was left; if it was removed, a detached object that is only good
        for reading.

    Raises:
        PermissionDeniedError: the user may not connect a mailbox.
        MailboxNotFoundError: no such mailbox, or it belongs to someone else (same answer, so
            another user's mailbox ids are not revealed).
    """
    _require(user)
    mailbox = db.scalars(select(Mailbox).where(Mailbox.id == mailbox_id).with_for_update()).first()
    if mailbox is None or mailbox.owner_id != user.id:
        raise MailboxNotFoundError
    if mailbox.connection_status == Status.NOT_CONNECTED:
        return mailbox
    previous = mailbox.connection_status
    delete_mailbox_token(db, mailbox.id)
    mailbox.connection_status = Status.NOT_CONNECTED
    mailbox.connected_at = None
    mailbox.approved_by_id = None
    mailbox.approved_at = None
    mailbox.status_note = None
    mailbox.microsoft_account_id = None
    # A mailbox that is no longer connected cannot be the main one; the owner picks again.
    mailbox.is_primary = False
    db.flush()
    removed = not _has_history(db, mailbox.id)
    record(
        db,
        action=AuditAction.MAILBOX_DISCONNECTED,
        actor_user_id=user.id,
        object_type="mailbox",
        object_id=str(mailbox.id),
        summary={"from": str(previous), "to": str(Status.NOT_CONNECTED), "removed": removed},
        ip_address=ip_address,
    )
    if removed:
        db.delete(mailbox)
    db.commit()
    return mailbox


def set_primary(
    db: Session, user: User, mailbox_id: uuid.UUID, *, ip_address: str | None = None
) -> Mailbox:
    """Make one of the user's own connected mailboxes their primary one (T-578).

    The primary mailbox is the one staff emails (for example the approval-request email to the
    admins) are sent from when the user has several. Any other primary mailbox of the same
    owner is cleared in the same transaction, so there is never more than one. Choosing the
    mailbox that is already primary changes nothing and writes no audit row.

    Raises:
        PermissionDeniedError: the user may not connect a mailbox.
        MailboxNotFoundError: no such mailbox, or it belongs to someone else (same answer).
        MailboxNotConnectedError: the mailbox is inactive or has no live Microsoft connection.
    """
    _require(user)
    # Lock every mailbox of the owner so two quick clicks cannot both end up primary.
    owned = list(db.scalars(select(Mailbox).where(Mailbox.owner_id == user.id).with_for_update()))
    mailbox = next((m for m in owned if m.id == mailbox_id), None)
    if mailbox is None:
        raise MailboxNotFoundError
    if not mailbox.is_active or mailbox.connection_status not in (
        Status.PENDING_APPROVAL,
        Status.APPROVED,
    ):
        raise MailboxNotConnectedError
    if mailbox.is_primary:
        return mailbox
    for other in owned:
        other.is_primary = False
    # Flush the clearing before the set, so the partial unique index never sees two rows.
    db.flush()
    mailbox.is_primary = True
    db.flush()
    record(
        db,
        action=AuditAction.MAILBOX_PRIMARY_SET,
        actor_user_id=user.id,
        object_type="mailbox",
        object_id=str(mailbox.id),
        summary={},
        ip_address=ip_address,
    )
    db.commit()
    return mailbox


def list_own_connections(db: Session, user: User) -> list[OwnConnection]:
    """The user's own mailboxes with their connection state, oldest first.

    Raises:
        PermissionDeniedError: the user may not connect a mailbox.
    """
    _require(user)
    mailboxes = list(
        db.scalars(select(Mailbox).where(Mailbox.owner_id == user.id).order_by(Mailbox.created_at))
    )
    with_token = set(
        db.scalars(
            select(MailboxToken.mailbox_id).where(
                MailboxToken.mailbox_id.in_([m.id for m in mailboxes])
            )
        )
    )
    expects_token = (Status.PENDING_APPROVAL, Status.APPROVED)
    return [
        OwnConnection(
            mailbox=m,
            needs_reconnect=m.connection_status in expects_token and m.id not in with_token,
        )
        for m in mailboxes
    ]
