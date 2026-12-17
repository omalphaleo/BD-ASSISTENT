"""Failure-injection tests: what each Microsoft failure does to a send, poll and invite (M7-A9).

Needed because test_graph_client.py only proves that the client maps a 401, 429, 5xx or timeout to
the right typed error; nothing proved where that error ends up. Each case here injects one failure
into the stateful FakeMicrosoft (real GraphClient, token layer and services run on PostgreSQL) and
asserts the end state a rep or admin would see: a row deferred, retried or failed with a safe
reason, never a double send; a poll that keeps its cursor and loses no mail; an invite that
creates nothing. Revoked consent (`invalid_grant`) is covered at every entry point. No test sleeps:
a retry is made due by moving the row's time, not by waiting.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

import pytest
from graph_fake_server import (  # noqa: F401 - fixtures are used by name
    FakeMicrosoft,
    microsoft_fixture,
    real_clock_afterwards_fixture,
    start_running_campaign,
    store_connection_token,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.content.models import EmailStructureStep
from app.core import clock
from app.core.models import User, UserRole
from app.core.passwords import hash_password
from app.leads.models import PersonEmail
from app.mail import graph_tokens, senders
from app.mail.connection_contracts import (
    GraphAuthError,
    GraphError,
    GraphThrottledError,
    GraphTransientError,
)
from app.mail.models import DeltaCursor, InboundMessage, SystemEmail
from app.mail.poller import poll_mailbox
from app.mail.source import get_mail_source
from app.mail.user_invites import (
    InviteDeliveryError,
    InviteReconnectNeededError,
    create_user_with_invite,
)
from app.outreach.contracts import SendOutcome
from app.outreach.models import Mailbox, OutreachMessage, OutreachMessageStatus, SendAttempt
from app.outreach.sending import send_message

FIRST = EmailStructureStep.FIRST_EMAIL
WORKER = "failure-worker"
ONE_HOUR_SECONDS = 3600
LONG_WAIT_SECONDS = 2 * ONE_HOUR_SECONDS
SLACK = timedelta(seconds=5)  # the clock moves a few milliseconds between the call and the check
Injection = Callable[[FakeMicrosoft], None]


def expire_and_revoke(fake: FakeMicrosoft) -> None:
    """Revoked consent: the access token stops working and Microsoft refuses the refresh token."""
    fake.expire_access_tokens()
    fake.revoke_consent()


# --- send path ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SendCase:
    """One injected failure on the send path and what the row must look like afterwards.

    Attributes:
        inject: Installs the failure on the fake.
        first: The outcome of the first attempt.
        reconnect: Whether the owner must be asked to reconnect (an auth failure).
        wait: A Retry-After the row's next retry may not be earlier than, in seconds.
    """

    inject: Injection
    first: SendOutcome
    reconnect: bool = False
    wait: int = 0


SEND_CASES = {
    "token_expired_once": SendCase(lambda f: f.fail("create_draft", 401), SendOutcome.SENT),
    "access_refused_twice": SendCase(
        lambda f: f.fail("create_draft", 401, times=2), SendOutcome.FAILED, reconnect=True
    ),
    "revoked_consent": SendCase(expire_and_revoke, SendOutcome.FAILED, reconnect=True),
    "throttled_on_draft": SendCase(
        lambda f: f.fail("create_draft", 429, retry_after=str(LONG_WAIT_SECONDS)),
        SendOutcome.RETRY_SCHEDULED,
        wait=LONG_WAIT_SECONDS,
    ),
    "server_error_on_draft": SendCase(
        lambda f: f.fail("create_draft", 503), SendOutcome.RETRY_SCHEDULED
    ),
    "timeout_on_draft": SendCase(lambda f: f.time_out("create_draft"), SendOutcome.RETRY_SCHEDULED),
    "throttled_on_send": SendCase(
        lambda f: f.fail("send_draft", 429, retry_after=str(LONG_WAIT_SECONDS)),
        SendOutcome.RETRY_SCHEDULED,
        wait=LONG_WAIT_SECONDS,
    ),
    "server_error_on_send": SendCase(
        lambda f: f.fail("send_draft", 502), SendOutcome.RETRY_SCHEDULED
    ),
    "timeout_before_the_send_happened": SendCase(
        lambda f: f.time_out("send_draft"), SendOutcome.RETRY_SCHEDULED
    ),
    # The crash window of spike 03: Microsoft sent the mail but the answer never came back.
    "timeout_after_the_send_happened": SendCase(
        lambda f: f.time_out("send_draft", after_effect=True), SendOutcome.RETRY_SCHEDULED
    ),
}


def make_due(message: OutreachMessage) -> None:
    """Move a retry slot into the past so the next send_message call may claim the row."""
    message.scheduled_for = clock.now() - timedelta(minutes=1)
    message.next_retry_at = None


@pytest.mark.parametrize("case_id", list(SEND_CASES))
def test_a_microsoft_failure_never_double_sends_and_leaves_a_safe_row(
    db_session: Session, microsoft: FakeMicrosoft, case_id: str
) -> None:
    """Each failure: the stated outcome, a reconnect alert only for auth, one email at most."""
    case = SEND_CASES[case_id]
    rows, _ = start_running_campaign(db_session)
    first = rows[FIRST]
    case.inject(microsoft)

    run = send_message(db_session, first.id, WORKER)

    assert run.claimed and run.outcome is case.first
    assert (run.reconnect_mailbox_id == first.mailbox_id) is case.reconnect
    if case.first is SendOutcome.SENT:
        assert first.status is OutreachMessageStatus.SENT
    elif case.first is SendOutcome.FAILED:
        assert first.status is OutreachMessageStatus.FAILED
        assert microsoft.messages_in("sentitems") == []
    else:
        assert first.status is OutreachMessageStatus.SCHEDULED
        assert first.next_retry_at is not None
        assert first.next_retry_at >= clock.now() + timedelta(seconds=case.wait) - SLACK
        # The retry, later: it finishes the same email and never creates or sends a second one.
        make_due(first)
        retry = send_message(db_session, first.id, WORKER)
        assert retry.outcome is SendOutcome.SENT
        assert first.status is OutreachMessageStatus.SENT
    created = microsoft.messages_in("drafts") + microsoft.messages_in("sentitems")
    assert len(created) <= 1
    assert len(microsoft.messages_in("sentitems")) == (0 if case.first is SendOutcome.FAILED else 1)


def test_the_draft_id_survives_a_failed_send(db_session: Session, microsoft: FakeMicrosoft) -> None:
    """A 5xx on send keeps the stored draft id; the retry sends that same Microsoft draft."""
    rows, _ = start_running_campaign(db_session)
    first = rows[FIRST]
    microsoft.fail("send_draft", 503)
    send_message(db_session, first.id, WORKER)
    stored_id = first.graph_draft_id
    assert stored_id is not None

    make_due(first)
    send_message(db_session, first.id, WORKER)

    assert first.graph_message_id == stored_id
    assert microsoft.count("create_draft") == 1


def test_a_failed_attempt_stores_a_reason_without_any_address_or_text(
    db_session: Session, microsoft: FakeMicrosoft
) -> None:
    """The stored error class is a short code: no recipient address, no Microsoft message."""
    rows, _ = start_running_campaign(db_session)
    first = rows[FIRST]
    microsoft.fail("create_draft", 503, code="SyntheticFault")

    send_message(db_session, first.id, WORKER)

    address = db_session.get(PersonEmail, first.person_email_id)
    assert address is not None
    attempt = db_session.scalars(
        select(SendAttempt).where(SendAttempt.message_id == first.id)
    ).one()
    assert attempt.error_class
    assert address.address.lower() not in attempt.error_class.lower()
    assert "synthetic" not in attempt.error_class.lower()


# --- poll path ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PollCase:
    """One injected failure on the poll path.

    Attributes:
        inject: Installs the failure on the fake.
        raises: The error the poll must raise, or None when the poll still succeeds.
    """

    inject: Injection
    raises: type[GraphError] | None


POLL_CASES = {
    "token_expired_once": PollCase(lambda f: f.fail("delta", 401), None),
    "access_refused_twice": PollCase(lambda f: f.fail("delta", 401, times=2), GraphAuthError),
    "revoked_consent": PollCase(expire_and_revoke, GraphAuthError),
    "throttled": PollCase(lambda f: f.fail("delta", 429, retry_after="60"), GraphThrottledError),
    "server_error": PollCase(lambda f: f.fail("delta", 503), GraphTransientError),
    "timeout": PollCase(lambda f: f.time_out("delta"), GraphTransientError),
}


def sent_with_waiting_reply(db: Session, fake: FakeMicrosoft) -> Mailbox:
    """Send step 1 through Graph and leave the prospect's reply waiting; return the mailbox."""
    rows, mailbox = start_running_campaign(db)
    first = rows[FIRST]
    senders.prepare_graph_draft(db, first)
    senders.deliver_message(db, first)
    first.status, first.sent_at = OutreachMessageStatus.SENT, clock.now()
    address = db.get(PersonEmail, first.person_email_id)
    assert address is not None
    fake.deliver_reply(
        fake.messages_in("sentitems")[0], from_address=address.address.lower(), body="Tell me more."
    )
    db.flush()
    return mailbox


def stored_replies(db: Session) -> int:
    """How many replies are stored."""
    return db.scalar(select(func.count()).select_from(InboundMessage)) or 0


@pytest.mark.parametrize("case_id", list(POLL_CASES))
def test_a_poll_failure_keeps_the_cursor_and_loses_no_mail(
    db_session: Session, microsoft: FakeMicrosoft, case_id: str
) -> None:
    """A failed poll raises the typed error, stores nothing, moves no cursor, loses no mail."""
    case = POLL_CASES[case_id]
    mailbox = sent_with_waiting_reply(db_session, microsoft)
    case.inject(microsoft)
    source = get_mail_source(db_session, mailbox)

    if case.raises is None:
        assert poll_mailbox(db_session, mailbox, source).stored == 1
        return
    with pytest.raises(case.raises):
        poll_mailbox(db_session, mailbox, source)

    cursor = db_session.scalars(
        select(DeltaCursor).where(DeltaCursor.mailbox_id == mailbox.id)
    ).one_or_none()
    assert stored_replies(db_session) == 0
    assert cursor is None or cursor.delta_token is None
    if case.raises is not GraphAuthError:
        # The failure was temporary: the very next poll still finds the waiting reply.
        assert poll_mailbox(db_session, mailbox, source).stored == 1


# --- invite path ----------------------------------------------------------------------------------

NEW_USER = "new.rep@example.com"


def admin_with_approved_mailbox(db: Session) -> User:
    """A committed admin with an approved, connected mailbox (the invite is sent from it)."""
    admin = User(
        email="admin@example.com",
        name="Ada Admin",
        password_hash=hash_password("an-old-password-123"),
        role=UserRole.ADMIN,
        is_active=True,
        must_change_password=False,
    )
    db.add(admin)
    db.flush()
    mailbox = Mailbox(
        address="admin-box@example.com",
        owner_id=admin.id,
        connection_status="approved",
    )
    db.add(mailbox)
    db.flush()
    store_connection_token(db, mailbox)
    db.commit()
    return admin


def invite(db: Session, admin: User) -> User:
    """Create the user and send the invite through the real service."""
    return create_user_with_invite(
        db,
        admin,
        name="New Rep",
        email=NEW_USER,
        role=UserRole.REP,
        login_url="https://bd.example.com/login",
        system_sender_email=None,
        ip_address=None,
    )


def count(db: Session, model: type) -> int:
    """Row count of a model."""
    return db.scalar(select(func.count()).select_from(model)) or 0


def test_an_invite_is_sent_from_the_admins_mailbox(
    db_session: Session, microsoft: FakeMicrosoft
) -> None:
    """Reference case: Microsoft accepts, the user exists and the mail is in Sent Items."""
    admin = admin_with_approved_mailbox(db_session)

    user = invite(db_session, admin)

    assert user.email == NEW_USER
    assert len(microsoft.messages_in("sentitems")) == 1


INVITE_CASES: dict[str, tuple[Injection, type[Exception] | None]] = {
    "token_expired_once": (lambda f: f.fail("send_mail", 401), None),
    "access_refused_twice": (
        lambda f: f.fail("send_mail", 401, times=2),
        InviteReconnectNeededError,
    ),
    "revoked_consent": (expire_and_revoke, InviteReconnectNeededError),
    "throttled": (lambda f: f.fail("send_mail", 429, retry_after="60"), InviteDeliveryError),
    "server_error": (lambda f: f.fail("send_mail", 503), InviteDeliveryError),
    "timeout": (lambda f: f.time_out("send_mail"), InviteDeliveryError),
}


@pytest.mark.parametrize("case_id", list(INVITE_CASES))
def test_an_invite_failure_creates_nothing(
    db_session: Session, microsoft: FakeMicrosoft, case_id: str
) -> None:
    """A failed invite raises the clean error and leaves no user, no record and no audit row."""
    inject, raises = INVITE_CASES[case_id]
    admin = admin_with_approved_mailbox(db_session)
    users_before, audits_before = count(db_session, User), count(db_session, AuditLog)
    graph_tokens._cache.clear()
    inject(microsoft)

    if raises is None:
        invite(db_session, admin)
        assert count(db_session, SystemEmail) == 1
        return
    with pytest.raises(raises):
        invite(db_session, admin)

    assert count(db_session, User) == users_before
    assert count(db_session, SystemEmail) == 0
    assert count(db_session, AuditLog) == audits_before
    assert microsoft.messages_in("sentitems") == []
