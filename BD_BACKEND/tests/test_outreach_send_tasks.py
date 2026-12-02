"""Tests of the send and recovery tasks and of how due sends are queued (M5-A7).

Needed because nothing sends unless the worker registers the tasks and the tick wrapper queues one
job per due `scheduled` row with a per-row queueing lock (decision 7). Registration is checked in
a fresh interpreter, like the worker, because pytest imports every model and would hide a missing
import. Queueing is checked with a recording stand-in for Procrastinate (no queue is touched).
Data is synthetic.
"""

import asyncio
import contextlib
import subprocess
import sys
import textwrap
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from factories.outreach import freeze_clock_at, make_startable_campaign
from procrastinate.exceptions import AlreadyEnqueued
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.models import User
from app.outreach import campaign_control as control
from app.outreach import tasks
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.scheduler import scheduler_tick

WEDNESDAY_10 = datetime(2026, 12, 9, 4, 30, tzinfo=UTC)  # 10:00 in Kolkata, inside the window

_SCRIPT = textwrap.dedent(
    """
    import app.outreach.tasks  # noqa: F401
    from sqlalchemy.orm import configure_mappers

    from app.worker import app

    configure_mappers()
    crons = {
        key[0]: task.cron for key, task in app.periodic_registry.periodic_tasks.items()
    }
    assert crons.get("outreach.scheduler_tick") == "* * * * *", crons
    assert crons.get("outreach.recover_stuck") == "*/5 * * * *", crons
    assert "outreach.send_message" in app.tasks, sorted(app.tasks)
    assert "outreach.send_message" not in crons  # queued per row, never periodic
    print("ok")
    """
)


class _RecordingTask:
    """Stands in for the Procrastinate send task: records each lock and queued message id."""

    def __init__(self, refuse: set[str] | None = None) -> None:
        self.queued: list[tuple[str, str]] = []
        self._refuse = refuse or set()
        self._lock = ""

    def configure(self, *, queueing_lock: str) -> "_RecordingTask":
        self._lock = queueing_lock
        return self

    async def defer_async(self, *, message_id: str) -> None:
        if self._lock in self._refuse:
            raise AlreadyEnqueued
        self.queued.append((self._lock, message_id))


@pytest.fixture(autouse=True)
def _real_clock() -> Iterator[None]:
    """Give every test the real clock back afterwards."""
    yield
    clock.reset_offset()


@pytest.fixture
def _use_test_session(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the task helpers read the test transaction instead of the development database."""
    monkeypatch.setattr(
        tasks, "_session_factory", lambda: lambda: contextlib.nullcontext(db_session)
    )


def test_the_worker_registers_the_send_task_and_both_periodic_jobs() -> None:
    """Fresh interpreter: the tick runs every minute, recovery every 5 minutes, sends are queued."""
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


def test_the_queueing_lock_is_per_message() -> None:
    """Two rows get two different locks; the same row always gets the same one."""
    first, second = uuid.uuid4(), uuid.uuid4()

    assert tasks.send_queueing_lock(first) == tasks.send_queueing_lock(first)
    assert tasks.send_queueing_lock(first) != tasks.send_queueing_lock(second)


@pytest.mark.usefixtures("_use_test_session")
def test_only_due_scheduled_rows_are_queued_once_each(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A scheduled row due now is queued; planned rows and a future retry slot are not."""
    freeze_clock_at(WEDNESDAY_10)
    campaign = make_startable_campaign(db_session)
    control.start_campaign(db_session, db_session.get(User, campaign.owner_id), campaign.id)
    scheduler_tick(db_session)
    rows = list(
        db_session.scalars(
            select(OutreachMessage).where(OutreachMessage.campaign_id == campaign.id)
        )
    )
    scheduled = [row for row in rows if row.status is OutreachMessageStatus.SCHEDULED]
    assert len(scheduled) == 1 and len(rows) == 3  # step 1 scheduled, steps 2 and 3 planned
    recorder = _RecordingTask()
    monkeypatch.setattr(tasks, "send_message_task", recorder)

    queued = asyncio.run(tasks.defer_due_sends())

    assert queued == 1
    assert recorder.queued == [
        (tasks.send_queueing_lock(scheduled[0].id), str(scheduled[0].id)),
    ]

    scheduled[0].scheduled_for = scheduled[0].scheduled_for + timedelta(hours=1)  # a future retry
    db_session.flush()
    assert asyncio.run(tasks.defer_due_sends()) == 0


@pytest.mark.usefixtures("_use_test_session")
def test_a_row_that_already_has_a_waiting_job_is_skipped(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The queueing lock refuses a second waiting job; the wrapper counts and carries on."""
    freeze_clock_at(WEDNESDAY_10)
    campaign = make_startable_campaign(db_session)
    control.start_campaign(db_session, db_session.get(User, campaign.owner_id), campaign.id)
    scheduler_tick(db_session)
    row = db_session.scalars(
        select(OutreachMessage).where(
            OutreachMessage.campaign_id == campaign.id,
            OutreachMessage.status == OutreachMessageStatus.SCHEDULED,
        )
    ).one()
    monkeypatch.setattr(
        tasks, "send_message_task", _RecordingTask(refuse={tasks.send_queueing_lock(row.id)})
    )

    assert asyncio.run(tasks.defer_due_sends()) == 0
