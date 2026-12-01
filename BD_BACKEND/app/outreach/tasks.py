"""Procrastinate tasks of the outreach module: the periodic scheduler tick (M5-A5).

Needed so the worker runs the scheduler every minute without a person pressing anything; the task
is a thin wrapper over `scheduler.scheduler_tick`. The send and recovery job names are fixed here
now and their tasks arrive in M5-A7. app.worker already lists this module in import_paths. Only
one tick may wait in the queue (queueing lock), and the service itself refuses to run two ticks at
once (advisory lock), so a slow tick never piles up work or double-counts a cap.
"""

from sqlalchemy.orm import sessionmaker

# The worker never imports every model, so without the whole registry a foreign key cannot find
# its table and mapper setup raises NoReferencedTableError (same reason as campaigns.tasks).
# Must stay before `from app.worker import app`, which rebinds `app`.
import app.models  # noqa: F401
from app.db import get_engine
from app.outreach.scheduler import scheduler_tick
from app.worker import app

SCHEDULER_TICK_TASK_NAME = "outreach.scheduler_tick"  # periodic, every minute (M5-A5)
SEND_MESSAGE_TASK_NAME = "outreach.send_message"  # one job per due message (M5-A7)
RECOVER_STUCK_TASK_NAME = "outreach.recover_stuck"  # periodic, resets stuck "sending" (M5-A7)

# Cron of the tick: every minute (m5.md section 8).
SCHEDULER_TICK_CRON = "* * * * *"


@app.periodic(cron=SCHEDULER_TICK_CRON)
@app.task(name=SCHEDULER_TICK_TASK_NAME, queueing_lock=SCHEDULER_TICK_TASK_NAME)
def scheduler_tick_task(timestamp: int) -> None:
    """Run one scheduler pass in its own session (counts are logged, never lead data).

    Args:
        timestamp: The scheduled run time that Procrastinate passes to every periodic task.
    """
    factory = sessionmaker(bind=get_engine(), expire_on_commit=False)
    with factory() as session:
        scheduler_tick(session)
