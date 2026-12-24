"""Tests for mail/connections.py: connect, disconnect and list a user's own mailboxes (M7-A7).

Needed to prove the address rules (M7-D12), the status by role (Admin approved, Rep pending, an
already approved Rep stays approved), that the token is stored only encrypted and deleted on
disconnect, that audit rows and alerts hold ids only, and that every OAuth failure is refused.
Runs on the real test PostgreSQL. Microsoft is replaced by a fake sign-in result, the job queue by
a recorder, and the encryption key is synthetic; nothing touches the network.
"""

import logging
import uuid

import pytest
from cryptography.fernet import Fernet
from factories.campaigns import make_campaign
from factories.core import make_user, make_user_session
from factories.outreach import make_mailbox
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.config import Settings
from app.core.clock import now
from app.core.models import User, UserRole
from app.core.permissions import PermissionDeniedError
from app.mail import connections, mailbox_approval, oauth, token_crypto
from app.mail.connection_contracts import MailboxEvent, MailboxEventPayload
from app.mail.connections import (
    AccountInUseError,
    GraphNotEnabledError,
    MailboxNotFoundError,
    MailboxOwnedElsewhereError,
    begin_connect,
    complete_connect,
    disconnect,
    list_own_connections,
)
from app.mail.mailbox_approval import approve_mailbox
from app.mail.models import MailboxToken, OAuthState
from app.mail.oauth import VerifiedMailbox
from app.mail.oauth_state import OAuthFlowError, create_state
from app.outreach.mailboxes import MailboxDisconnectedError, disconnected_ids
from app.outreach.models import Mailbox, MailboxConnectionStatus

PENDING = MailboxConnectionStatus.PENDING_APPROVAL
APPROVED = MailboxConnectionStatus.APPROVED
REJECTED = MailboxConnectionStatus.REJECTED
NOT_CONNECTED = MailboxConnectionStatus.NOT_CONNECTED

REFRESH_TOKEN = "synthetic-refresh-token-value"
ACCOUNT_ID = "synthetic-ms-account-1"
ADDRESS = "connect.user@example.com"


@pytest.fixture(autouse=True)
def graph_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stand in for MAIL_PROVIDER=graph: a synthetic key, the Microsoft settings, graph enabled."""
    key = SecretStr(Fernet.generate_key().decode())
    crypto_settings = Settings.model_construct(
        mail_token_encryption_key=key,
        mail_token_encryption_key_version=1,
        mail_token_encryption_key_previous=None,
    )
    monkeypatch.setattr(token_crypto, "get_settings", lambda: crypto_settings)
    oauth_settings = Settings.model_construct(
        ms_client_id="synthetic-client-id",
        ms_client_secret=SecretStr("synthetic-client-secret"),
        ms_tenant_id="synthetic-tenant",
        ms_redirect_uri="https://bd.example.com/api/mail/oauth/callback",
    )
    monkeypatch.setattr(oauth, "get_settings", lambda: oauth_settings)
    monkeypatch.setattr(connections, "graph_enabled", lambda: True)


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> list[MailboxEventPayload]:
    """Stand in for the job queue: records each alert the service would queue, sends nothing."""
    events: list[MailboxEventPayload] = []
    monkeypatch.setattr(connections, "queue_mailbox_event", events.append)
    return events


def sign_in_as(
    monkeypatch: pytest.MonkeyPatch, *, address: str = ADDRESS, account_id: str = ACCOUNT_ID
) -> None:
    """Make Microsoft's sign-in verify this account (stands in for the token and /me calls)."""

    def fake_sign_in(code: str, verifier: str, *, client: object = None) -> VerifiedMailbox:
        return VerifiedMailbox(
            address=address,
            microsoft_account_id=account_id,
            refresh_token=REFRESH_TOKEN,
            scope="Mail.Send Mail.ReadWrite User.Read",
        )

    monkeypatch.setattr(connections.oauth, "complete_sign_in", fake_sign_in)


def connect(db: Session, user: User, session_id: uuid.UUID | None = None) -> Mailbox:
    """Run a whole connect: start a state for the user's session and complete the callback."""
    session_id = session_id or make_user_session(db, user=user).id
    pending = create_state(db, user_id=user.id, session_id=session_id)
    return complete_connect(db, user, session_id, code="synthetic-code", state=pending.state)


def stored_token(db: Session, mailbox: Mailbox) -> MailboxToken | None:
    """The token row of a mailbox, or None."""
    return db.scalar(select(MailboxToken).where(MailboxToken.mailbox_id == mailbox.id))


def audit_rows(db: Session, action: str) -> list[AuditLog]:
    """The audit rows of one action."""
    return list(db.scalars(select(AuditLog).where(AuditLog.action == action)))


# --- Status by role ------------------------------------------------------------------------------


def test_rep_connect_creates_a_pending_mailbox_and_alerts_admins(
    db_session: Session, queued: list[MailboxEventPayload], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Rep with no row yet: a new owned mailbox, pending, token stored encrypted, alert queued."""
    sign_in_as(monkeypatch)
    rep = make_user(db_session)

    mailbox = connect(db_session, rep)

    assert mailbox.address == ADDRESS and mailbox.owner_id == rep.id
    assert mailbox.connection_status == PENDING
    assert mailbox.microsoft_account_id == ACCOUNT_ID and mailbox.connected_at is not None
    token = stored_token(db_session, mailbox)
    assert token is not None and REFRESH_TOKEN.encode() not in bytes(token.encrypted_refresh_token)
    assert queued == [MailboxEventPayload(mailbox.id, MailboxEvent.CONNECTED_PENDING, rep.id)]
    (row,) = audit_rows(db_session, "mailbox.connected")
    assert row.summary == {"status": "pending_approval", "created": True}


def test_admin_connect_is_approved_at_once_with_no_alert(
    db_session: Session, queued: list[MailboxEventPayload], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An Admin's connection is approved by that admin immediately and queues no alert."""
    sign_in_as(monkeypatch)
    admin = make_user(db_session, role=UserRole.ADMIN)

    mailbox = connect(db_session, admin)

    assert mailbox.connection_status == APPROVED
    assert mailbox.approved_by_id == admin.id and mailbox.approved_at is not None
    assert queued == []


def test_rep_links_an_admin_created_row_they_own(
    db_session: Session, queued: list[MailboxEventPayload], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An existing not_connected row owned by the Rep is linked, not duplicated."""
    sign_in_as(monkeypatch)
    rep = make_user(db_session)
    existing = make_mailbox(db_session, owner=rep, address=ADDRESS)

    mailbox = connect(db_session, rep)

    assert mailbox.id == existing.id and mailbox.connection_status == PENDING
    assert db_session.scalars(select(Mailbox).where(Mailbox.address == ADDRESS)).all() == [existing]


def test_rep_reconnect_of_an_approved_mailbox_stays_approved(
    db_session: Session, queued: list[MailboxEventPayload], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same Microsoft account, already approved: the approval, approver and time are kept."""
    sign_in_as(monkeypatch)
    rep, admin = make_user(db_session), make_user(db_session, role=UserRole.ADMIN)
    approved_at = now()
    make_mailbox(
        db_session,
        owner=rep,
        address=ADDRESS,
        connection_status=APPROVED,
        microsoft_account_id=ACCOUNT_ID,
        approved_by_id=admin.id,
        approved_at=approved_at,
    )

    mailbox = connect(db_session, rep)

    assert mailbox.connection_status == APPROVED
    assert mailbox.approved_by_id == admin.id and mailbox.approved_at == approved_at
    assert stored_token(db_session, mailbox) is not None
    assert queued == []


def test_rejected_mailbox_reconnect_goes_back_to_pending_and_clears_the_note(
    db_session: Session, queued: list[MailboxEventPayload], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rejected Rep mailbox starts a fresh decision: pending, old note and approver cleared."""
    sign_in_as(monkeypatch)
    rep = make_user(db_session)
    make_mailbox(
        db_session,
        owner=rep,
        address=ADDRESS,
        connection_status=REJECTED,
        status_note="not this one",
        approved_by_id=make_user(db_session, role=UserRole.ADMIN).id,
        approved_at=now(),
    )

    mailbox = connect(db_session, rep)

    assert mailbox.connection_status == PENDING
    assert mailbox.status_note is None and mailbox.approved_by_id is None
    assert len(queued) == 1


# --- Address rules (M7-D12) ----------------------------------------------------------------------


def test_row_owned_by_another_user_is_refused(
    db_session: Session, queued: list[MailboxEventPayload], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another user's mailbox address cannot be connected, for a Rep or an Admin."""
    sign_in_as(monkeypatch)
    make_mailbox(db_session, owner=make_user(db_session), address=ADDRESS)

    for user in (make_user(db_session), make_user(db_session, role=UserRole.ADMIN)):
        with pytest.raises(MailboxOwnedElsewhereError):
            connect(db_session, user)
    assert queued == []


def test_unowned_shared_row_is_refused_for_a_rep_and_claimed_by_an_admin(
    db_session: Session, queued: list[MailboxEventPayload], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A shared mailbox (no owner): a Rep is refused; an Admin becomes the owner, approved."""
    sign_in_as(monkeypatch)
    shared = make_mailbox(db_session, address=ADDRESS)

    with pytest.raises(MailboxOwnedElsewhereError):
        connect(db_session, make_user(db_session))
    admin = make_user(db_session, role=UserRole.ADMIN)
    mailbox = connect(db_session, admin)

    assert mailbox.id == shared.id and mailbox.owner_id == admin.id
    assert mailbox.connection_status == APPROVED


def test_microsoft_account_already_on_another_row_is_refused(
    db_session: Session, queued: list[MailboxEventPayload], monkeypatch: pytest.MonkeyPatch
) -> None:
    """One Microsoft account maps to one mailbox row: a second row cannot take it."""
    sign_in_as(monkeypatch)
    make_mailbox(
        db_session, owner=make_user(db_session), address="other@example.com",
        microsoft_account_id=ACCOUNT_ID,
    )  # fmt: skip
    rep = make_user(db_session)

    with pytest.raises(AccountInUseError):
        connect(db_session, rep)

    # Also refused when the account sits on a row with a different address than the new one.
    make_mailbox(db_session, owner=rep, address=ADDRESS)
    with pytest.raises(AccountInUseError):
        connect(db_session, rep)


# --- Sign-in failures ----------------------------------------------------------------------------


def test_state_replay_expiry_and_wrong_session_are_refused(
    db_session: Session, queued: list[MailboxEventPayload], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A used state, an expired state and a state from another session never connect anything."""
    sign_in_as(monkeypatch)
    rep = make_user(db_session)
    session_id = make_user_session(db_session, user=rep).id

    pending = create_state(db_session, user_id=rep.id, session_id=session_id)
    complete_connect(db_session, rep, session_id, code="c", state=pending.state)
    with pytest.raises(OAuthFlowError) as replay:
        complete_connect(db_session, rep, session_id, code="c", state=pending.state)
    assert replay.value.reason == "state_reused"

    other = create_state(db_session, user_id=rep.id, session_id=session_id)
    other_session = make_user_session(db_session, user=rep).id
    with pytest.raises(OAuthFlowError) as wrong:
        complete_connect(db_session, rep, other_session, code="c", state=other.state)
    assert wrong.value.reason == "state_invalid"

    for row in db_session.scalars(select(OAuthState)):
        row.expires_at = now()
    db_session.flush()
    with pytest.raises(OAuthFlowError) as expired:
        complete_connect(db_session, rep, session_id, code="c", state=other.state)
    assert expired.value.reason == "state_expired"


def test_state_of_another_user_is_refused(
    db_session: Session, queued: list[MailboxEventPayload], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A callback signed in as a different user than the one who started it is state_invalid."""
    sign_in_as(monkeypatch)
    starter, intruder = make_user(db_session), make_user(db_session)
    session_id = make_user_session(db_session, user=starter).id
    pending = create_state(db_session, user_id=starter.id, session_id=session_id)

    with pytest.raises(OAuthFlowError) as raised:
        complete_connect(db_session, intruder, session_id, code="c", state=pending.state)

    assert raised.value.reason == "state_invalid"


def test_declined_consent_and_missing_parameters_are_refused(
    db_session: Session, queued: list[MailboxEventPayload], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Microsoft's error parameter, a missing state and a missing code each give a fixed reason."""
    sign_in_as(monkeypatch)
    rep = make_user(db_session)
    session_id = make_user_session(db_session, user=rep).id
    state = create_state(db_session, user_id=rep.id, session_id=session_id).state

    cases = [
        ({"code": None, "state": state, "error": "access_denied"}, "consent_denied"),
        ({"code": "c", "state": None}, "state_invalid"),
        ({"code": None, "state": state}, "code_rejected"),
    ]
    for arguments, reason in cases:
        with pytest.raises(OAuthFlowError) as raised:
            complete_connect(db_session, rep, session_id, **arguments)  # type: ignore[arg-type]
        assert raised.value.reason == reason
    assert queued == []


def test_mock_mode_refuses_connect_but_not_the_list(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MAIL_PROVIDER=mock: begin and complete are refused; listing own mailboxes still works."""
    monkeypatch.setattr(connections, "graph_enabled", lambda: False)
    rep = make_user(db_session)
    session_id = make_user_session(db_session, user=rep).id

    with pytest.raises(GraphNotEnabledError):
        begin_connect(db_session, rep, session_id)
    with pytest.raises(GraphNotEnabledError):
        complete_connect(db_session, rep, session_id, code="c", state="s")
    assert list_own_connections(db_session, rep) == []


def test_inactive_user_may_not_connect(db_session: Session) -> None:
    """The service re-checks CONNECT_OWN_MAILBOX: a deactivated user is refused everywhere."""
    inactive = make_user(db_session, is_active=False)
    session_id = make_user_session(db_session, user=inactive).id
    mailbox = make_mailbox(db_session, owner=inactive)

    with pytest.raises(PermissionDeniedError):
        begin_connect(db_session, inactive, session_id)
    with pytest.raises(PermissionDeniedError):
        complete_connect(db_session, inactive, session_id, code="c", state="s")
    with pytest.raises(PermissionDeniedError):
        disconnect(db_session, inactive, mailbox.id)
    with pytest.raises(PermissionDeniedError):
        list_own_connections(db_session, inactive)


def test_begin_connect_returns_the_microsoft_url_with_a_fresh_state(db_session: Session) -> None:
    """begin_connect stores a hashed state and returns an authorize URL carrying it (S256)."""
    rep = make_user(db_session)

    url = begin_connect(db_session, rep, make_user_session(db_session, user=rep).id)

    assert url.startswith("https://login.microsoftonline.com/synthetic-tenant/oauth2/v2.0/")
    assert "code_challenge_method=S256" in url
    assert db_session.scalars(select(OAuthState).where(OAuthState.user_id == rep.id)).one()


# --- Disconnect ----------------------------------------------------------------------------------


def test_disconnect_deletes_the_token_and_clears_everything(
    db_session: Session, queued: list[MailboxEventPayload], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Disconnect with history: row kept, token gone, fields cleared, audited."""
    sign_in_as(monkeypatch)
    admin = make_user(db_session, role=UserRole.ADMIN)
    mailbox = connect(db_session, admin)
    make_campaign(db_session, owner=admin, mailbox_id=mailbox.id)
    assert stored_token(db_session, mailbox) is not None

    disconnect(db_session, admin, mailbox.id)

    assert stored_token(db_session, mailbox) is None
    assert mailbox.connection_status == NOT_CONNECTED
    assert mailbox.connected_at is None and mailbox.microsoft_account_id is None
    assert mailbox.approved_by_id is None and mailbox.approved_at is None
    assert mailbox.status_note is None and mailbox.owner_id == admin.id
    (row,) = audit_rows(db_session, "mailbox.disconnected")
    assert row.summary == {"from": "approved", "to": "not_connected", "removed": False}
    assert queued == []  # decision 2: audit only, no alert


def test_reconnecting_a_disconnected_mailbox_reuses_the_row_and_needs_approval_again(
    db_session: Session, queued: list[MailboxEventPayload], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Disconnect then connect the same address: one row, pending again, no longer disconnected."""
    sign_in_as(monkeypatch)
    # The approval service queues its own alert; keep it away from the real job queue.
    monkeypatch.setattr(mailbox_approval, "queue_mailbox_event", queued.append)
    rep = make_user(db_session)
    admin = make_user(db_session, role=UserRole.ADMIN)
    first = connect(db_session, rep)
    make_campaign(db_session, owner=rep, mailbox_id=first.id)
    approve_mailbox(db_session, admin, first.id)
    disconnect(db_session, rep, first.id)
    assert disconnected_ids(db_session, [first]) == {first.id}

    with pytest.raises(MailboxDisconnectedError):
        approve_mailbox(db_session, admin, first.id)
    assert first.connection_status == NOT_CONNECTED

    again = connect(db_session, rep)

    assert again.id == first.id
    assert again.connection_status == PENDING and again.approved_by_id is None
    assert disconnected_ids(db_session, [again]) == set()
    assert len(db_session.scalars(select(Mailbox).where(Mailbox.address == ADDRESS)).all()) == 1


def test_disconnecting_an_unused_mailbox_removes_it_for_anyone_to_connect(
    db_session: Session, queued: list[MailboxEventPayload], monkeypatch: pytest.MonkeyPatch
) -> None:
    """No history: the row and token are deleted and another user can connect the address."""
    sign_in_as(monkeypatch)
    rep = make_user(db_session)
    admin = make_user(db_session, role=UserRole.ADMIN)
    first = connect(db_session, rep)

    disconnect(db_session, rep, first.id)

    assert db_session.get(Mailbox, first.id) is None
    assert stored_token(db_session, first) is None
    (row,) = audit_rows(db_session, "mailbox.disconnected")
    assert row.summary["removed"] is True

    again = connect(db_session, admin)

    assert again.id != first.id and again.owner_id == admin.id


def test_disconnect_repeat_is_a_silent_no_op(
    db_session: Session, queued: list[MailboxEventPayload], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Disconnecting a kept, unconnected mailbox changes nothing and writes no second audit."""
    sign_in_as(monkeypatch)
    rep = make_user(db_session)
    mailbox = connect(db_session, rep)
    make_campaign(db_session, owner=rep, mailbox_id=mailbox.id)

    disconnect(db_session, rep, mailbox.id)
    disconnect(db_session, rep, mailbox.id)

    assert len(audit_rows(db_session, "mailbox.disconnected")) == 1


def test_disconnect_of_another_users_mailbox_looks_like_not_found(db_session: Session) -> None:
    """Object-level check: someone else's mailbox, even for an Admin, is 'not found' and kept."""
    owner = make_user(db_session)
    mailbox = make_mailbox(db_session, owner=owner, connection_status=APPROVED)
    db_session.add(MailboxToken(mailbox_id=mailbox.id, encrypted_refresh_token=b"x", scope="s"))
    db_session.flush()

    for intruder in (make_user(db_session), make_user(db_session, role=UserRole.ADMIN)):
        with pytest.raises(MailboxNotFoundError):
            disconnect(db_session, intruder, mailbox.id)
    with pytest.raises(MailboxNotFoundError):
        disconnect(db_session, owner, uuid.uuid4())
    assert mailbox.connection_status == APPROVED and stored_token(db_session, mailbox) is not None


# --- List ----------------------------------------------------------------------------------------


def test_list_shows_only_own_mailboxes_with_the_derived_reconnect_flag(db_session: Session) -> None:
    """needs_reconnect is true only for a pending or approved mailbox that has no token."""
    rep = make_user(db_session)
    with_token = make_mailbox(db_session, owner=rep, connection_status=APPROVED)
    db_session.add(MailboxToken(mailbox_id=with_token.id, encrypted_refresh_token=b"x", scope="s"))
    no_token = make_mailbox(db_session, owner=rep, connection_status=PENDING)
    never = make_mailbox(db_session, owner=rep)
    make_mailbox(db_session, owner=make_user(db_session), connection_status=APPROVED)
    db_session.flush()

    flags = {c.mailbox.id: c.needs_reconnect for c in list_own_connections(db_session, rep)}

    assert flags == {with_token.id: False, no_token.id: True, never.id: False}


# --- Secrets -------------------------------------------------------------------------------------


def test_no_token_state_or_address_reaches_logs_or_audit(
    db_session: Session,
    queued: list[MailboxEventPayload],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Connect and disconnect leave the token, the state and the address out of logs and audit."""
    sign_in_as(monkeypatch)
    rep = make_user(db_session)
    session_id = make_user_session(db_session, user=rep).id
    pending = create_state(db_session, user_id=rep.id, session_id=session_id)

    with caplog.at_level(logging.DEBUG):
        mailbox = complete_connect(db_session, rep, session_id, code="c", state=pending.state)
        disconnect(db_session, rep, mailbox.id)

    everything = caplog.text + " ".join(
        str(row.summary) for row in db_session.scalars(select(AuditLog))
    )
    for secret in (REFRESH_TOKEN, pending.state, ADDRESS):
        assert secret not in everything
