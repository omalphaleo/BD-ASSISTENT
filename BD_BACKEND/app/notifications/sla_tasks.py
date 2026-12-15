"""Hourly job that sends the SLA reminders of unhandled replies (M6-B3, D-032, D-105).

Needed so a reply is never forgotten: every hour the worker runs sla.sla_sweep(), which opens
missing clocks, closes handled ones and reminds the campaign owner inside business hours. A thin
wrapper: all rules live in sla.py. app.worker lists this module in import_paths.
"""

import logging
from typing import Final

from sqlalchemy.orm import sessionmaker

# The worker never imports every model, so the whole registry must load before mapper setup
# (same reason as outreach.tasks). Must stay before `from app.worker import app`.
import app.models  # noqa: F401
from app.core.clock_service import refresh_offset
from app.db import get_engine
from app.notifications.sla import sla_sweep
from app.worker import app

logger = logging.getLogger(__name__)

SLA_REMINDERS_TASK_NAME: Final = "notifications.sla_reminders"  # periodic, hourly (plan §8)
SLA_REMINDERS_CRON: Final = "0 * * * *"


def _session_factory() -> sessionmaker:
    """A session factory for one task run (expire_on_commit=False: the sweep commits per row)."""
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


@app.periodic(cron=SLA_REMINDERS_CRON)
@app.task(name=SLA_REMINDERS_TASK_NAME, queueing_lock=SLA_REMINDERS_TASK_NAME)
def sla_reminders_task(timestamp: int) -> None:
    """Run one SLA sweep.

    Args:
        timestamp: The scheduled run time that Procrastinate passes to every periodic task.
    """
    with _session_factory()() as session:
        # Keep the process clock in step with the admin test clock so the demo can advance it.
        refresh_offset(session)
        result = sla_sweep(session)
    # Counts only: never lead data or reply text in logs.
    logger.info(
        "sla sweep: %d opened, %d closed, %d reminders, %d emails",
        result.opened,
        result.closed,
        result.reminded,
        result.emailed,
    )
