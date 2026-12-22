"""Tests of the mail worker tasks: registration, locks, failure isolation, notify queueing (M6-A6).

Needed because nothing runs unless the worker registers the poll and triage tasks, and because
the task wrappers carry the rules around the services: one lock per mailbox, a failing mailbox
never stops the others (decision 5), notify is queued by name for every reply with a category
and never for bounces (decision 6), and a triage failure is raised so the sweep retries it
(decision 8). Registration is checked in a fresh interpreter, like the worker. Data is synthetic.
"""

import asyncio
import contextlib
import subprocess
import sys
import textwrap
import uuid

import pytest
from factories.mail import make_inbound_message, make_sent_sequence
from factories.outreach import make_mailbox
from procrastinate.exceptions import AlreadyEnqueued
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.fake_classifier import fake_classifier
from app.core.models import JobLock
from app.mail import tasks
from app.mail.locks import acquire_mailbox_lock
from app.mail.models import BounceKind, ReplyCategory
from app.mail.poller import PollResult
from app.mail.reply_contracts import NOTIFY_REPLY_TASK_NAME, InboundCandidate, ReplyOutcome
from app.notifications.reply_tasks import notify_reply_queueing_lock
from app.outreach.models import Mailbox

_SCRIPT = textwrap.dedent(
    """
    import app.mail.tasks  # noqa: F401
    from sqlalchemy.orm import configure_mappers

    from app.worker import app

    configure_mappers()
    crons = {key[0]: task.cron for key, task in app.periodic_registry.periodic_tasks.items()}
    assert crons.get("mail.poll_mailboxes") == "*/3 * * * *", crons
    assert "mail.triage_inbound" in app.tasks, sorted(app.tasks)
    assert "mail.triage_inbound" not in crons  # queued per reply, never periodic
    print("ok")
    """
)


class _RecordingTask:
    """Stands in for a Procrastinate task: records each queueing lock and keyword arguments."""

    def __init__(self, refuse: bool = False) -> None:
        self.queued: list[tuple[str, dict[str, str]]] = []
        self._refuse = refuse
        self._lock = ""

    def configure(self, *, queueing_lock: str) -> "_RecordingTask":
        self._lock = queueing_lock
        return self

    async def defer_async(self, **kwargs: str) -> None:
        if self._refuse:
            raise AlreadyEnqueued
        self.queued.append((self._lock, kwargs))


class _RecordingApp:
    """Stands in for the worker app: records the jobs queued by task name."""

    def __init__(self, refuse: bool = False) -> None:
        self.names: list[str] = []
        self.task = _RecordingTask(refuse)

    def configure_task(self, *, name: str, queueing_lock: str) -> _RecordingTask:
        self.names.append(name)
        return self.task.configure(queueing_lock=queueing_lock)


class _EmptySource:
    """A MailSource with no mail."""

    def __init__(self) -> None:
        self.polled = 0

    def poll(self, mailbox: Mailbox) -> list[InboundCandidate]:
        self.polled += 1
        return []


class _BrokenSource:
    """A MailSource whose connection fails."""

    def poll(self, mailbox: Mailbox) -> list[InboundCandidate]:
        raise ConnectionError("down")


@pytest.fixture
def _use_test_session(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the task helpers use the test transaction instead of the development database."""
    monkeypatch.setattr(
        tasks, "_session_factory", lambda: lambda: contextlib.nullcontext(db_session)
    )


def _lock_count(db: Session) -> int:
    """How many lock rows exist."""
    return db.scalar(select(func.count()).select_from(JobLock)) or 0


def test_the_worker_registers_the_poll_every_three_minutes_and_the_triage_task() -> None:
    """Fresh interpreter: poll_mailboxes is periodic (*/3), triage_inbound is registered only."""
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


def test_the_notify_queueing_lock_matches_the_notifications_one() -> None:
    """Mail repeats the lock string (it cannot import notifications); the two must stay equal."""
    reply_id = uuid.uuid4()
    assert tasks.notify_queueing_lock(reply_id) == notify_reply_queueing_lock(reply_id)


@pytest.mark.usefixtures("_use_test_session")
def test_only_active_mailboxes_are_polled(db_session: Session) -> None:
    """An inactive mailbox is left out of the poll list."""
    active = make_mailbox(db_session)
    make_mailbox(db_session, is_active=False)
    assert active.id in tasks._active_mailbox_ids()
    assert len(tasks._active_mailbox_ids()) == 1


@pytest.mark.usefixtures("_use_test_session")
def test_a_poll_holds_the_lock_and_releases_it(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A normal poll reads the source once and leaves no lock row behind."""
    mailbox = make_mailbox(db_session)
    source = _EmptySource()
    monkeypatch.setattr(tasks, "get_mail_source", lambda db, box: source)
    result = tasks._poll_one(mailbox.id)
    assert result is not None and source.polled == 1
    assert _lock_count(db_session) == 0


@pytest.mark.usefixtures("_use_test_session")
def test_a_locked_mailbox_is_skipped(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """While another worker holds the mailbox, this poll reads nothing and keeps its lock."""
    mailbox = make_mailbox(db_session)
    acquire_mailbox_lock(db_session, mailbox.id, "other-worker")
    source = _EmptySource()
    monkeypatch.setattr(tasks, "get_mail_source", lambda db, box: source)
    assert tasks._poll_one(mailbox.id) is None
    assert source.polled == 0 and _lock_count(db_session) == 1


@pytest.mark.usefixtures("_use_test_session")
def test_a_failed_poll_still_releases_its_lock(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The source raises: the error reaches the caller and the lock row is deleted."""
    mailbox = make_mailbox(db_session)
    monkeypatch.setattr(tasks, "get_mail_source", lambda db, box: _BrokenSource())
    with pytest.raises(ConnectionError):
        tasks._poll_one(mailbox.id)
    assert _lock_count(db_session) == 0


def test_one_failing_mailbox_does_not_stop_the_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mailbox one fails, mailbox two is polled and its waiting reply gets a triage job."""
    first, second, reply_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    recorder = _RecordingTask()

    def poll_one(mailbox_id: uuid.UUID) -> PollResult | None:
        if mailbox_id == first:
            raise ConnectionError("down")
        return PollResult(0, 0, 0, 0, (reply_id,))

    monkeypatch.setattr(tasks, "_active_mailbox_ids", lambda: [first, second])
    monkeypatch.setattr(tasks, "_poll_one", poll_one)
    monkeypatch.setattr(tasks, "triage_inbound_task", recorder)
    asyncio.run(tasks.poll_mailboxes_task.func(timestamp=0))
    assert recorder.queued == [
        (tasks.triage_queueing_lock(reply_id), {"inbound_message_id": str(reply_id)})
    ]


def test_a_triage_job_already_waiting_is_not_queued_twice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AlreadyEnqueued from Procrastinate is a normal outcome, not an error."""
    monkeypatch.setattr(tasks, "triage_inbound_task", _RecordingTask(refuse=True))
    assert asyncio.run(tasks._queue_triage(uuid.uuid4())) is False


def _outcome(reply_id: uuid.UUID | None, category: ReplyCategory | None) -> ReplyOutcome:
    """A reply outcome with the given id and category."""
    return ReplyOutcome(inbound_message_id=reply_id, category=category, method=None)


@pytest.mark.parametrize("category", list(ReplyCategory))
def test_notify_is_queued_by_name_for_every_category(
    monkeypatch: pytest.MonkeyPatch, category: ReplyCategory
) -> None:
    """Every reply with a category queues notify_reply once, with the shared queueing lock."""
    reply_id = uuid.uuid4()
    recorder = _RecordingApp()
    monkeypatch.setattr(tasks, "_triage_one", lambda _id: _outcome(reply_id, category))
    monkeypatch.setattr(tasks, "app", recorder)
    asyncio.run(tasks.triage_inbound_task.func(inbound_message_id=str(reply_id)))
    assert recorder.names == [NOTIFY_REPLY_TASK_NAME]
    assert recorder.task.queued == [
        (tasks.notify_queueing_lock(reply_id), {"inbound_message_id": str(reply_id)})
    ]


@pytest.mark.parametrize(
    "outcome",
    [
        None,
        _outcome(None, None),  # the D-080 exception: no reply row
        ReplyOutcome(uuid.uuid4(), None, None, bounce=BounceKind.PERMANENT),  # a bounce
    ],
)
def test_notify_is_not_queued_without_a_category(
    monkeypatch: pytest.MonkeyPatch, outcome: ReplyOutcome | None
) -> None:
    """A missing reply, the D-080 exception and a bounce queue no alert (D-096)."""
    recorder = _RecordingApp()
    monkeypatch.setattr(tasks, "_triage_one", lambda _id: outcome)
    monkeypatch.setattr(tasks, "app", recorder)
    asyncio.run(tasks.triage_inbound_task.func(inbound_message_id=str(uuid.uuid4())))
    assert recorder.names == []


def test_an_already_queued_notify_job_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    """If a notify job already waits, the triage job still finishes normally."""
    reply_id = uuid.uuid4()
    monkeypatch.setattr(
        tasks, "_triage_one", lambda _id: _outcome(reply_id, ReplyCategory.INTERESTED)
    )
    monkeypatch.setattr(tasks, "app", _RecordingApp(refuse=True))
    asyncio.run(tasks.triage_inbound_task.func(inbound_message_id=str(reply_id)))


def test_a_triage_failure_is_raised_so_the_sweep_can_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unexpected error fails the job and queues no alert."""
    recorder = _RecordingApp()

    def broken(_id: uuid.UUID) -> ReplyOutcome | None:
        raise RuntimeError("database error")

    monkeypatch.setattr(tasks, "_triage_one", broken)
    monkeypatch.setattr(tasks, "app", recorder)
    with pytest.raises(RuntimeError):
        asyncio.run(tasks.triage_inbound_task.func(inbound_message_id=str(uuid.uuid4())))
    assert recorder.names == []


@pytest.mark.usefixtures("_use_test_session")
def test_triage_one_triages_a_real_stored_reply(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The job body builds the provider, triages the stored reply and returns its outcome."""
    sequence = make_sent_sequence(db_session)
    inbound = make_inbound_message(db_session, thread=sequence.thread, body_text="Not now")
    monkeypatch.setattr(tasks, "build_triage_provider", lambda settings: fake_classifier("not_now"))
    outcome = tasks._triage_one(inbound.id)
    assert outcome is not None and outcome.category is ReplyCategory.NOT_NOW


def test_the_worker_registers_the_unmatched_unsubscribe_alert() -> None:
    """Fresh interpreter: loading the worker's notify tasks registers the poller's alert hook."""
    script = (
        "import app.notifications.reply_tasks\n"
        "from app.mail import reply_contracts\n"
        "assert reply_contracts._unmatched_unsubscribe_alerts\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
