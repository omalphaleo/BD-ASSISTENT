"""Backend flow tests of the mailbox alerts: connect, decide, reconnect, read (M7-B9).

Needed because test_mailbox_alerts.py proves the alert rules on hand-built rows and A9's flow test
only records which alerts the services would queue ("B4 owns the sending"). Nothing yet chained the
real services to the real alert job: a Rep signs in with Microsoft, the Admin's bell shows it, the
Admin decides, the Rep's bell shows the decision, a failed send asks for a reconnect. Here the real
services queue through the real `queue_mailbox_event` and `queue_reconnect_alert` code (only the
job queue is a recorder) and each recorded job is then run through the real task body on
PostgreSQL. It also checks what the alerts must never hold (an address, an admin note, a token)
and the dedupe rule (no second alert while the first is unread). Microsoft is the stateful
`FakeMicrosoft`; data is synthetic.
"""

import asyncio
import contextlib
import uuid
from collections.abc import Callable
from urllib.parse import parse_qs, urlparse

import pytest
from factories.core import make_user, make_user_session
from factories.outreach import make_mailbox
from graph_fake_server import (  # noqa: F401 - fixtures are used by name
    VALID_CODE,
    FakeMicrosoft,
    microsoft_fixture,
    real_clock_afterwards_fixture,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.models import User, UserRole
from app.mail import connections, mailbox_approval
from app.mail.mailbox_approval import approve_mailbox, reject_mailbox, revoke_mailbox
from app.notifications import mailbox_tasks
from app.notifications.models import Notification, NotificationType
from app.outreach import tasks as outreach_tasks
from app.outreach.models import Mailbox, MailboxConnectionStatus

Connection = MailboxConnectionStatus
REP_NAME = "Priya Synthetic"
ADMIN_NOTE = "private admin reason"


class RecordingApp:
    """Stands in for the Procrastinate app: records each queued job's arguments, runs nothing."""

    def __init__(self) -> None:
        self.jobs: list[dict[str, str]] = []

    def configure_task(self, **options: object) -> "RecordingApp":
        """Accept the task options (name and queueing lock) the real code passes."""
        return self

    def open_async(self) -> contextlib.nullcontext:
        """Stand in for the connection the API process opens before queueing."""
        return contextlib.nullcontext()

    async def defer_async(self, **kwargs: str) -> None:
        """Record the job; the test runs the task body itself."""
        self.jobs.append(kwargs)


@pytest.fixture
def job_queue(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> RecordingApp:
    """Record the alert jobs the real services queue, and let the test run them.

    Both queue entry points (approval and connect through `mailbox_approval`, the failed send
    through `outreach.tasks`) are pointed at one recorder. The alert task opens its own session in
    production, so here it gets the test session instead, as the worker's session would be.
    """
    recorder = RecordingApp()
    monkeypatch.setattr(mailbox_approval, "app", recorder)
    monkeypatch.setattr(outreach_tasks, "app", recorder)
    monkeypatch.setattr(
        mailbox_tasks, "_session_factory", lambda: lambda: contextlib.nullcontext(db_session)
    )
    return recorder


@pytest.fixture
def drain(job_queue: RecordingApp) -> Callable[[], int]:
    """Run every recorded alert job through the real task body; returns how many ran."""

    def run_all() -> int:
        jobs, job_queue.jobs = job_queue.jobs, []
        for job in jobs:
            mailbox_tasks.notify_mailbox_event_task(**job)
        return len(jobs)

    return run_all


def _alerts(db: Session, user: User) -> list[Notification]:
    """The user's alerts, oldest first."""
    return list(
        db.scalars(
            select(Notification)
            .where(Notification.user_id == user.id)
            .order_by(Notification.created_at, Notification.id)
        )
    )


def _types(db: Session, user: User) -> list[NotificationType]:
    """The types of the user's alerts, oldest first."""
    return [alert.type for alert in _alerts(db, user)]


def _connect(db: Session, user: User, fake: FakeMicrosoft) -> Mailbox:
    """The user owns a mailbox and signs in with Microsoft for that address (begin, callback)."""
    mailbox = make_mailbox(db, owner=user)
    fake.mail = mailbox.address
    session = make_user_session(db, user=user)
    url = connections.begin_connect(db, user, session.id)
    state = parse_qs(urlparse(url).query)["state"][0]
    return connections.complete_connect(db, user, session.id, code=VALID_CODE, state=state)


def _people(db: Session) -> tuple[User, User]:
    """A named rep and an admin, both active."""
    rep = make_user(db, role=UserRole.REP, name=REP_NAME)
    admin = make_user(db, role=UserRole.ADMIN)
    return rep, admin


def test_rep_connect_then_decisions_reach_the_right_bells(
    db_session: Session, microsoft: FakeMicrosoft, job_queue: RecordingApp, drain: Callable[[], int]
) -> None:
    """Connect alerts the admin only; approve then revoke alert the rep only, with fixed links."""
    rep, admin = _people(db_session)

    mailbox = _connect(db_session, rep, microsoft)
    assert drain() == 1
    assert _types(db_session, admin) == [NotificationType.MAILBOX_PENDING_APPROVAL]
    assert _alerts(db_session, admin)[0].title.startswith(REP_NAME)
    assert _alerts(db_session, admin)[0].link == "/admin/mailboxes"
    assert _alerts(db_session, rep) == []

    approve_mailbox(db_session, admin, mailbox.id)
    assert drain() == 1
    revoke_mailbox(db_session, admin, mailbox.id, ADMIN_NOTE)
    assert drain() == 1

    titles = [(a.title, a.link) for a in _alerts(db_session, rep)]
    assert titles == [
        ("Your mailbox was approved", "/mailboxes"),
        ("Your mailbox was revoked", "/mailboxes"),
    ]
    assert _types(db_session, admin) == [NotificationType.MAILBOX_PENDING_APPROVAL]


def test_an_admin_connection_is_approved_at_once_and_alerts_nobody(
    db_session: Session, microsoft: FakeMicrosoft, job_queue: RecordingApp, drain: Callable[[], int]
) -> None:
    """An Admin's own connection needs no approval, so no alert is queued or created."""
    _, admin = _people(db_session)
    other_admin = make_user(db_session, role=UserRole.ADMIN)

    mailbox = _connect(db_session, admin, microsoft)

    assert mailbox.connection_status is Connection.APPROVED
    assert drain() == 0
    assert _alerts(db_session, admin) == [] and _alerts(db_session, other_admin) == []


def test_a_rejection_alerts_the_rep_and_a_reconnect_starts_a_fresh_request(
    db_session: Session, microsoft: FakeMicrosoft, job_queue: RecordingApp, drain: Callable[[], int]
) -> None:
    """Reject alerts the rep; the rep's reconnect is pending again and alerts the admin again."""
    rep, admin = _people(db_session)
    mailbox = _connect(db_session, rep, microsoft)
    drain()
    reject_mailbox(db_session, admin, mailbox.id, ADMIN_NOTE)
    drain()
    assert [a.title for a in _alerts(db_session, rep)] == ["Your mailbox was rejected"]

    # The first admin alert is still unread, so the second request adds nothing (dedupe) ...
    _connect_again(db_session, rep, microsoft, mailbox)
    drain()
    assert len(_alerts(db_session, admin)) == 1
    # ... and once the admin has read it, the next request alerts again.
    _alerts(db_session, admin)[0].read_at = clock.now()
    db_session.flush()
    reject_mailbox(db_session, admin, mailbox.id, ADMIN_NOTE)
    drain()
    _connect_again(db_session, rep, microsoft, mailbox)
    drain()
    assert len(_alerts(db_session, admin)) == 2


def _connect_again(db: Session, user: User, fake: FakeMicrosoft, mailbox: Mailbox) -> None:
    """The user signs in again for the same mailbox address (a reconnect)."""
    fake.mail = mailbox.address
    session = make_user_session(db, user=user)
    url = connections.begin_connect(db, user, session.id)
    state = parse_qs(urlparse(url).query)["state"][0]
    connections.complete_connect(db, user, session.id, code=VALID_CODE, state=state)


def test_a_failed_send_asks_the_owner_to_reconnect_once_while_unread(
    db_session: Session, microsoft: FakeMicrosoft, job_queue: RecordingApp, drain: Callable[[], int]
) -> None:
    """The send path's reconnect request becomes one bell alert for the owner, not a repeat."""
    rep, admin = _people(db_session)
    mailbox = _connect(db_session, rep, microsoft)
    approve_mailbox(db_session, admin, mailbox.id)
    drain()
    before = len(_alerts(db_session, rep))

    asyncio.run(outreach_tasks.queue_reconnect_alert(mailbox.id))
    asyncio.run(outreach_tasks.queue_reconnect_alert(mailbox.id))
    drain()

    alerts = _alerts(db_session, rep)
    assert len(alerts) == before + 1
    assert alerts[-1].type is NotificationType.MAILBOX_NEEDS_RECONNECT
    assert alerts[-1].link == "/mailboxes"


def test_a_disconnect_queues_and_creates_no_alert(
    db_session: Session, microsoft: FakeMicrosoft, job_queue: RecordingApp, drain: Callable[[], int]
) -> None:
    """A rep's own disconnect is audit-only (A7): nothing is queued, nobody is alerted."""
    rep, admin = _people(db_session)
    mailbox = _connect(db_session, rep, microsoft)
    approve_mailbox(db_session, admin, mailbox.id)
    drain()
    counts = (len(_alerts(db_session, rep)), len(_alerts(db_session, admin)))

    connections.disconnect(db_session, rep, mailbox.id)

    assert drain() == 0
    assert (len(_alerts(db_session, rep)), len(_alerts(db_session, admin))) == counts


def test_no_alert_holds_an_address_an_admin_note_or_a_token(
    db_session: Session, microsoft: FakeMicrosoft, job_queue: RecordingApp, drain: Callable[[], int]
) -> None:
    """Across the whole flow no alert title or link contains the address, the note or the token."""
    rep, admin = _people(db_session)
    mailbox = _connect(db_session, rep, microsoft)
    approve_mailbox(db_session, admin, mailbox.id)
    revoke_mailbox(db_session, admin, mailbox.id, ADMIN_NOTE)
    asyncio.run(outreach_tasks.queue_reconnect_alert(mailbox.id))
    drain()

    every_alert = _alerts(db_session, rep) + _alerts(db_session, admin)
    assert every_alert
    for alert in every_alert:
        text = f"{alert.title} {alert.link}".lower()
        assert mailbox.address.lower() not in text
        assert ADMIN_NOTE not in text
        assert microsoft.refresh_token.lower() not in text
        assert alert.emailed_at is None  # in-app only in M7 (U15)


def test_a_job_for_a_deleted_mailbox_is_harmless(
    db_session: Session, job_queue: RecordingApp, drain: Callable[[], int]
) -> None:
    """A job that outlives its mailbox adds nothing and does not raise (it would loop otherwise)."""
    job_queue.jobs.append({"mailbox_id": str(uuid.uuid4()), "event": "revoked"})

    assert drain() == 1
    assert db_session.scalars(select(Notification)).all() == []
