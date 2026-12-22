"""Periodic job that emails the copy of every in-app alert not yet emailed (T-626).

Needed so every alert type reaches the user's inbox (a failed send, a mailbox waiting for
approval, a decision on a request...) without adding an email call to each of the places that
create alerts: the sweep finds alerts with no `emailed_at` and emails them. A thin wrapper over
email_delivery.email_pending_alerts(); the queueing lock keeps two runs from overlapping, and
`emailed_at` makes a repeated run harmless.
"""

import asyncio
import logging
from typing import Final

from sqlalchemy.orm import sessionmaker

# The worker never imports every model, so the whole registry must load before mapper setup
# (same reason as approval_email_tasks). Must stay before `from app.worker import app`.
import app.models  # noqa: F401
from app.db import get_engine
from app.notifications.email_delivery import email_pending_alerts
from app.worker import app

logger = logging.getLogger(__name__)

EMAIL_PENDING_ALERTS_TASK_NAME: Final = "notifications.email_pending_alerts"
EMAIL_PENDING_ALERTS_CRON: Final = "* * * * *"  # every minute


def _run_sweep() -> int:
    """Run one sweep in its own session (blocking; called from a worker thread)."""
    with sessionmaker(bind=get_engine(), expire_on_commit=False)() as session:
        return email_pending_alerts(session)


@app.periodic(cron=EMAIL_PENDING_ALERTS_CRON)
@app.task(name=EMAIL_PENDING_ALERTS_TASK_NAME, queueing_lock=EMAIL_PENDING_ALERTS_TASK_NAME)
async def email_pending_alerts_task(timestamp: int) -> None:
    """Email the alerts that have no email copy yet.

    Args:
        timestamp: The scheduled run time that Procrastinate passes to every periodic task.
    """
    sent = await asyncio.to_thread(_run_sweep)
    if sent:
        # A count only: never names, addresses or alert text in logs.
        logger.info("email_pending_alerts: %d emails sent", sent)
