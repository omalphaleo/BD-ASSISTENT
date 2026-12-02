"""Tests that the worker runs the scheduler tick every minute and that ticks never overlap (M5-A5).

Needed because the tick is the project's first periodic job: if the worker did not register it, or
two ticks could run together, nothing would be scheduled or the global caps could be exceeded
(D-083). The registration is checked in a fresh interpreter, like the worker, because pytest
imports every model and would hide a missing import. Data is synthetic.
"""

import subprocess
import sys
import textwrap

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.outreach.scheduler import SCHEDULER_LOCK_KEY, scheduler_tick

# Runs in a clean process: only the worker's own task module is imported, then the registry and
# the mappers are checked the way the worker needs them.
_SCRIPT = textwrap.dedent(
    """
    import app.outreach.tasks  # noqa: F401
    from sqlalchemy.orm import configure_mappers

    from app.worker import app

    configure_mappers()
    periodic = [
        (key, task.cron)
        for key, task in app.periodic_registry.periodic_tasks.items()
        if key[0] == "outreach.scheduler_tick"
    ]
    assert len(periodic) == 1, periodic
    assert periodic[0][1] == "* * * * *", periodic
    assert "outreach.scheduler_tick" in app.tasks, sorted(app.tasks)
    print("ok")
    """
)


def test_worker_registers_the_scheduler_tick_to_run_every_minute() -> None:
    """Fresh interpreter, only outreach.tasks imported: one periodic tick, cron every minute."""
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


def test_a_second_tick_does_nothing_while_one_holds_the_lock(
    db_session: Session, migrated_engine: Engine
) -> None:
    """With the advisory lock held by another connection, the tick returns ran=False at once."""
    with migrated_engine.connect() as other:
        other.execute(text("SELECT pg_advisory_lock(:key)"), {"key": SCHEDULER_LOCK_KEY})
        try:
            result = scheduler_tick(db_session)
        finally:
            other.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": SCHEDULER_LOCK_KEY})
    assert (result.ran, result.considered, result.scheduled) == (False, 0, 0)


def test_the_lock_is_free_again_after_a_tick(migrated_engine: Engine) -> None:
    """A finished tick releases its transaction lock, so the next tick (or worker) can run.

    Uses a plain session that really commits (db_session keeps one outer transaction open, which
    would hold the lock until the test ends). The tick writes no rows when nothing is due.
    """
    with Session(migrated_engine) as ticker:
        assert scheduler_tick(ticker).ran is True
    with migrated_engine.connect() as other:
        got = other.execute(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": SCHEDULER_LOCK_KEY}
        ).scalar_one()
        other.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": SCHEDULER_LOCK_KEY})
    assert got is True
