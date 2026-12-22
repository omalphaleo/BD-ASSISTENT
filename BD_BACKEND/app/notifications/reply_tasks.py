"""Job that alerts people about a new reply (M6-B1).

Needed so the mail pipeline can queue `notifications.notify_reply` by name
(NOTIFY_REPLY_TASK_NAME) after triage without importing notifications. The task is a thin
wrapper over reply_alerts.notify_new_reply() and sla.start_sla() (M6-B3), then (M6-B2) the
email copy of the saved alerts. A retry is safe: no second alert is added and an alert already
emailed is not emailed again.
"""

import logging
import uuid

from sqlalchemy.orm import sessionmaker

# The worker never imports every model, so the whole registry must load before mapper setup
# (same reason as outreach.tasks). Must stay before `from app.worker import app`.
import app.models  # noqa: F401
from app.db import get_engine
from app.mail.reply_contracts import NOTIFY_REPLY_TASK_NAME

# Imported for its effect: it registers the poller's unmatched-unsubscribe alert in the worker.
from app.notifications import unsubscribe_alerts  # noqa: F401
from app.notifications.email_delivery import email_reply_alerts
from app.notifications.reply_alerts import notify_new_reply
from app.notifications.sla import start_sla
from app.worker import app

logger = logging.getLogger(__name__)

__all__ = ["NOTIFY_REPLY_TASK_NAME", "notify_reply_queueing_lock", "notify_reply_task"]


def notify_reply_queueing_lock(inbound_message_id: uuid.UUID) -> str:
    """The queueing lock that allows one waiting notify job per reply.

    The task cannot carry a per-reply lock itself (it is queued by name), so the code that
    queues the job passes this value as its queueing lock.
    """
    return f"notify_reply:{inbound_message_id}"


def _session_factory() -> sessionmaker:
    """A session factory for one task run."""
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


@app.task(name=NOTIFY_REPLY_TASK_NAME)
def notify_reply_task(inbound_message_id: str) -> None:
    """Create the reply alerts for one stored reply and commit them.

    Args:
        inbound_message_id: The `inbound_messages` id, as text.
    """
    reply_id = uuid.UUID(inbound_message_id)
    with _session_factory()() as session:
        added = notify_new_reply(session, reply_id)
        # M6-B3: the follow-up clock opens in the same transaction as the alerts (decision 1).
        start_sla(session, reply_id)
        session.commit()
        # M6-B2: the email copy runs only after the alerts are saved, in its own short
        # transaction, so a mail problem can never roll back or hide an alert.
        emailed = email_reply_alerts(session, reply_id)
        session.commit()
    # Ids and counts only: never lead data or reply text in logs.
    logger.info("notify_reply: %d alerts, %d emails for reply %s", added, emailed, reply_id)
