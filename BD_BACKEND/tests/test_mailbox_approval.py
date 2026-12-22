"""Tests of the mailbox approval service and routes (M7-B3).

Needed because a Rep's mailbox may only send once an Admin approves it (plan 11.4, T-470), and
reject and revoke must also delete the stored token, audit the decision and alert the owner. Covers
every valid and invalid transition, repeats, tokens, audit content, the alert queueing, the
reconnect reset and the HTTP answers. Everything uses synthetic users and mailboxes; Microsoft and
the job queue are never called (the queueing function is replaced by a recorder).
"""

import uuid
from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.core import make_user
from factories.outreach import make_mailbox
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.services import AuditAction, record
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.core.permissions import PermissionDeniedError
from app.db import get_session
from app.mail import mailbox_approval
from app.mail.connection_contracts import MailboxEvent, MailboxEventPayload
from app.mail.mailbox_approval import (
    InvalidTransitionError,
    MailboxInactiveError,
    NoteInvalidError,
    OwnerInactiveError,
    approve_mailbox,
    list_approvals,
    reject_mailbox,
    reset_on_reconnect,
    revoke_mailbox,
)
from app.mail.models import MailboxToken
from app.main import app as real_app
from app.outreach.mailboxes import MailboxNotFoundError
from app.outreach.models import Mailbox, MailboxConnectionStatus

PENDING = MailboxConnectionStatus.PENDING_APPROVAL
APPROVED = MailboxConnectionStatus.APPROVED
REJECTED = MailboxConnectionStatus.REJECTED
REVOKED = MailboxConnectionStatus.REVOKED
NOT_CONNECTED = MailboxConnectionStatus.NOT_CONNECTED


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> list[MailboxEventPayload]:
    """Stand in for the job queue: records each alert the service would queue, sends nothing."""
    events: list[MailboxEventPayload] = []
    monkeypatch.setattr(mailbox_approval, "queue_mailbox_event", events.append)
    return events


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def _admin(session: Session) -> User:
    """An active admin."""
    return make_user(session, role=UserRole.ADMIN)


def _client(session: Session, app: FastAPI, user: User) -> TestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(session, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _mailbox(session: Session, status: MailboxConnectionStatus, **overrides: object) -> Mailbox:
    """A mailbox owned by a new rep, in the given status, with a stored (fake) token."""
    owner = overrides.pop("owner", None) or make_user(session)
    mailbox = make_mailbox(session, owner=owner, connection_status=status, **overrides)
    session.add(
        MailboxToken(
            mailbox_id=mailbox.id, encrypted_refresh_token=b"not-a-real-token", scope="Mail.Send"
        )
    )
    session.flush()
    return mailbox


def _has_token(session: Session, mailbox: Mailbox) -> bool:
    """True if the mailbox still has a stored token row."""
    row = session.scalar(select(MailboxToken).where(MailboxToken.mailbox_id == mailbox.id))
    return row is not None


def _audit(session: Session, action: str) -> list[AuditLog]:
    """The audit rows of one action."""
    return list(session.scalars(select(AuditLog).where(AuditLog.action == action)))


# --- Approve -------------------------------------------------------------------------------------


def test_approve_pending_sets_status_approver_and_alerts(
    db_session: Session, queued: list[MailboxEventPayload]
) -> None:
    """Approve a pending mailbox: approved, approver set, token kept, audited, alert queued."""
    admin = _admin(db_session)
    mailbox = _mailbox(db_session, PENDING)

    view = approve_mailbox(db_session, admin, mailbox.id, "  welcome  ")

    assert view.mailbox.connection_status == APPROVED
    assert mailbox.approved_by_id == admin.id and mailbox.approved_at is not None
    assert mailbox.status_note == "welcome"
    assert _has_token(db_session, mailbox)
    assert queued == [MailboxEventPayload(mailbox.id, MailboxEvent.APPROVED, admin.id)]
    (row,) = _audit(db_session, "mailbox.approved")
    assert row.summary == {"from": "pending_approval", "to": "approved", "note_given": True}


def test_audit_never_holds_the_note_text(db_session: Session, queued: list) -> None:
    """The audit row records that a note was given, never what it said."""
    mailbox = _mailbox(db_session, PENDING)
    reject_mailbox(db_session, _admin(db_session), mailbox.id, "Jane Doe asked us not to")
    (row,) = _audit(db_session, "mailbox.rejected")
    assert "Jane" not in str(row.summary)


def test_approve_repeat_is_a_silent_no_op(db_session: Session, queued: list) -> None:
    """Approving an approved mailbox returns it unchanged: no second audit row, no second alert."""
    admin = _admin(db_session)
    mailbox = _mailbox(db_session, PENDING)
    approve_mailbox(db_session, admin, mailbox.id)
    approve_mailbox(db_session, admin, mailbox.id)
    assert len(queued) == 1
    assert len(_audit(db_session, "mailbox.approved")) == 1


@pytest.mark.parametrize("status", [NOT_CONNECTED, REJECTED, REVOKED])
def test_approve_from_other_status_is_invalid(db_session: Session, queued: list, status) -> None:
    """Approve is only valid from pending; anything else raises and changes nothing."""
    mailbox = _mailbox(db_session, status)
    with pytest.raises(InvalidTransitionError):
        approve_mailbox(db_session, _admin(db_session), mailbox.id)
    assert mailbox.connection_status == status and queued == []


def test_approve_refuses_inactive_mailbox_and_owner(db_session: Session, queued: list) -> None:
    """A deactivated mailbox, or one whose owner is inactive or missing, cannot be approved."""
    admin = _admin(db_session)
    inactive = _mailbox(db_session, PENDING, is_active=False)
    with pytest.raises(MailboxInactiveError):
        approve_mailbox(db_session, admin, inactive.id)
    gone_owner = _mailbox(db_session, PENDING, owner=make_user(db_session, is_active=False))
    with pytest.raises(OwnerInactiveError):
        approve_mailbox(db_session, admin, gone_owner.id)
    ownerless = make_mailbox(db_session, connection_status=PENDING)
    with pytest.raises(OwnerInactiveError):
        approve_mailbox(db_session, admin, ownerless.id)
    assert queued == []


# --- Reject and revoke ---------------------------------------------------------------------------


def test_reject_pending_deletes_token(db_session: Session, queued: list) -> None:
    """Reject: status rejected, note saved, stored token deleted, owner alerted."""
    admin = _admin(db_session)
    mailbox = _mailbox(db_session, PENDING)
    reject_mailbox(db_session, admin, mailbox.id, "Use the shared mailbox")
    assert mailbox.connection_status == REJECTED
    assert mailbox.status_note == "Use the shared mailbox"
    assert not _has_token(db_session, mailbox)
    assert queued[0].event == MailboxEvent.REJECTED


def test_revoke_approved_deletes_token(db_session: Session, queued: list) -> None:
    """Revoke: status revoked, token deleted, audited, owner alerted."""
    mailbox = _mailbox(db_session, APPROVED)
    revoke_mailbox(db_session, _admin(db_session), mailbox.id, "Left the team")
    assert mailbox.connection_status == REVOKED
    assert not _has_token(db_session, mailbox)
    assert queued[0].event == MailboxEvent.REVOKED
    assert len(_audit(db_session, "mailbox.revoked")) == 1


def test_reject_and_revoke_repeat_are_no_ops(db_session: Session, queued: list) -> None:
    """Repeating a reject or revoke changes nothing and alerts once only."""
    admin = _admin(db_session)
    rejected = _mailbox(db_session, PENDING)
    reject_mailbox(db_session, admin, rejected.id, "no")
    reject_mailbox(db_session, admin, rejected.id, "no")
    revoked = _mailbox(db_session, APPROVED)
    revoke_mailbox(db_session, admin, revoked.id, "no")
    revoke_mailbox(db_session, admin, revoked.id, "no")
    assert len(queued) == 2


def test_reject_approved_and_revoke_pending_are_invalid(db_session: Session, queued: list) -> None:
    """Reject only from pending, revoke only from approved."""
    admin = _admin(db_session)
    with pytest.raises(InvalidTransitionError):
        reject_mailbox(db_session, admin, _mailbox(db_session, APPROVED).id, "x")
    with pytest.raises(InvalidTransitionError):
        revoke_mailbox(db_session, admin, _mailbox(db_session, PENDING).id, "x")
    assert queued == []


@pytest.mark.parametrize("note", ["", "   ", "x" * 501])
def test_reject_and_revoke_need_a_valid_note(db_session: Session, queued: list, note: str) -> None:
    """A blank or over-long note is refused before anything changes."""
    admin = _admin(db_session)
    pending = _mailbox(db_session, PENDING)
    approved = _mailbox(db_session, APPROVED)
    with pytest.raises(NoteInvalidError):
        reject_mailbox(db_session, admin, pending.id, note)
    with pytest.raises(NoteInvalidError):
        revoke_mailbox(db_session, admin, approved.id, note)
    assert pending.connection_status == PENDING and approved.connection_status == APPROVED


def test_unknown_mailbox_and_non_admin(db_session: Session, queued: list) -> None:
    """Unknown id raises not found; a non-admin actor is refused inside the service."""
    with pytest.raises(MailboxNotFoundError):
        approve_mailbox(db_session, _admin(db_session), uuid.uuid4())
    mailbox = _mailbox(db_session, PENDING)
    with pytest.raises(PermissionDeniedError):
        approve_mailbox(db_session, make_user(db_session), mailbox.id)
    with pytest.raises(PermissionDeniedError):
        list_approvals(db_session, make_user(db_session, role=UserRole.REP))


# --- List ----------------------------------------------------------------------------------------


def test_list_defaults_to_pending_oldest_first(db_session: Session) -> None:
    """The list shows only pending mailboxes by default; a status filter shows the others."""
    admin = _admin(db_session)
    first = _mailbox(db_session, PENDING)
    second = _mailbox(db_session, PENDING)
    approved = _mailbox(db_session, APPROVED)
    assert [v.mailbox.id for v in list_approvals(db_session, admin)] == [first.id, second.id]
    assert [v.mailbox.id for v in list_approvals(db_session, admin, APPROVED)] == [approved.id]


# --- Reconnect -----------------------------------------------------------------------------------


def test_reset_on_reconnect_for_rep_and_admin(db_session: Session) -> None:
    """A Rep's reconnect goes to pending and clears the old decision; an Admin's is approved."""
    admin = _admin(db_session)
    rep = make_user(db_session)
    revoked = _mailbox(db_session, REVOKED, approved_by_id=admin.id, status_note="old reason")
    reset_on_reconnect(revoked, is_admin=False, user_id=rep.id)
    assert revoked.connection_status == PENDING
    assert (revoked.approved_by_id, revoked.approved_at, revoked.status_note) == (None, None, None)

    rejected = _mailbox(db_session, REJECTED, status_note="old reason")
    reset_on_reconnect(rejected, is_admin=True, user_id=admin.id)
    assert rejected.connection_status == APPROVED
    assert rejected.approved_by_id == admin.id and rejected.approved_at is not None
    assert rejected.status_note is None


# --- Queueing ------------------------------------------------------------------------------------


def test_queueing_failure_never_undoes_the_decision(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the job queue is down, the committed decision stands and nothing is raised."""

    async def broken(payload: MailboxEventPayload) -> None:
        raise ConnectionError("queue down")

    monkeypatch.setattr(mailbox_approval, "_defer_event", broken)
    mailbox = _mailbox(db_session, PENDING)
    approve_mailbox(db_session, _admin(db_session), mailbox.id)
    assert mailbox.connection_status == APPROVED


def test_queue_defers_task_by_name_with_ids_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """The deferred job uses the contract's task name, carries only ids and the event, is locked."""
    seen: dict[str, object] = {}

    class FakeConfigured:
        """Stand-in for the configured Procrastinate task: records the job arguments."""

        async def defer_async(self, **kwargs: object) -> None:
            seen["kwargs"] = kwargs

    class FakeContext:
        """Stand-in for `app.open_async()`: opens nothing."""

        async def __aenter__(self) -> None:
            return None

        async def __aexit__(self, *exc: object) -> None:
            return None

    class FakeApp:
        """Stand-in for the Procrastinate app: records the task options."""

        def configure_task(self, **options: object) -> FakeConfigured:
            seen["options"] = options
            return FakeConfigured()

        def open_async(self) -> FakeContext:
            return FakeContext()

    monkeypatch.setattr(mailbox_approval, "app", FakeApp())
    mailbox_id, actor = uuid.uuid4(), uuid.uuid4()
    payload = MailboxEventPayload(mailbox_id, MailboxEvent.REVOKED, actor)
    mailbox_approval.queue_mailbox_event(payload)
    assert seen["options"] == {
        "name": "notifications.notify_mailbox_event",
        "queueing_lock": f"mailbox_event:{mailbox_id}:revoked",
    }
    assert seen["kwargs"] == {
        "mailbox_id": str(mailbox_id),
        "event": "revoked",
        "actor_user_id": str(actor),
    }


# --- HTTP ----------------------------------------------------------------------------------------


def test_routes_full_flow(db_session: Session, app: FastAPI, queued: list) -> None:
    """Admin lists pending, approves one, rejects another with a note, and revokes the first."""
    admin = _admin(db_session)
    a, b = _mailbox(db_session, PENDING), _mailbox(db_session, PENDING)
    client = _client(db_session, app, admin)

    listed = client.get("/mailbox-approvals").json()["items"]
    assert [i["mailbox_id"] for i in listed] == [str(a.id), str(b.id)]
    assert "token" not in str(listed).lower()

    ok = client.post(f"/mailbox-approvals/{a.id}/approve", json={})
    assert ok.status_code == 200 and ok.json()["connection_status"] == "approved"
    rej = client.post(f"/mailbox-approvals/{b.id}/reject", json={"note": "no"})
    assert rej.json()["connection_status"] == "rejected" and rej.json()["status_note"] == "no"
    rev = client.post(f"/mailbox-approvals/{a.id}/revoke", json={"note": "left"})
    assert rev.json()["connection_status"] == "revoked"


def test_routes_errors(db_session: Session, app: FastAPI, queued: list) -> None:
    """404 unknown mailbox, 409 invalid transition, 422 missing or blank note."""
    client = _client(db_session, app, _admin(db_session))
    pending = _mailbox(db_session, PENDING)
    assert client.post(f"/mailbox-approvals/{uuid.uuid4()}/approve", json={}).status_code == 404
    bad = client.post(f"/mailbox-approvals/{pending.id}/revoke", json={"note": "x"})
    assert bad.status_code == 409 and bad.json()["code"] == "invalid_transition"
    blank = client.post(f"/mailbox-approvals/{pending.id}/reject", json={"note": "  "})
    assert blank.status_code == 422 and blank.json()["code"] == "note_invalid"
    assert client.post(f"/mailbox-approvals/{pending.id}/reject", json={}).status_code == 422


def test_routes_refuse_to_approve_a_disconnected_mailbox(
    db_session: Session, app: FastAPI, queued: list
) -> None:
    """A disconnected mailbox answers 409 mailbox_disconnected and stays not connected."""
    client = _client(db_session, app, _admin(db_session))
    mailbox = make_mailbox(db_session, owner=make_user(db_session))
    record(
        db_session,
        action=AuditAction.MAILBOX_DISCONNECTED,
        object_type="mailbox",
        object_id=str(mailbox.id),
    )

    response = client.post(f"/mailbox-approvals/{mailbox.id}/approve", json={})

    assert response.status_code == 409
    assert response.json() == {
        "detail": "This mailbox is disconnected. The owner must connect it again.",
        "code": "mailbox_disconnected",
    }
    assert mailbox.connection_status == MailboxConnectionStatus.NOT_CONNECTED
    assert queued == []


def test_routes_refuse_rep(db_session: Session, app: FastAPI) -> None:
    """A rep gets 403 on the list and on every action."""
    mailbox = _mailbox(db_session, PENDING)
    for role in (UserRole.REP,):
        client = _client(db_session, app, make_user(db_session, role=role))
        assert client.get("/mailbox-approvals").status_code == 403
        for action in ("approve", "reject", "revoke"):
            response = client.post(f"/mailbox-approvals/{mailbox.id}/{action}", json={"note": "x"})
            assert response.status_code == 403
    assert mailbox.connection_status == PENDING
