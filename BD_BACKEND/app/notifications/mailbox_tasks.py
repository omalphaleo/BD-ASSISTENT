"""Job that alerts people about a mailbox connection event (M7-B4).

Needed so `mail` (approval service) and `outreach` (send path) can queue
`notifications.notify_mailbox_event` by name (NOTIFY_MAILBOX_EVENT_TASK_NAME) without importing
notifications. The task is a thin wrapper over mailbox_alerts.notify_mailbox_event(); a retry is
safe because an alert still unread is never added twice. Ids only travel in the job.
"""

import logging
import uuid

from sqlalchemy.orm import sessionmaker

# The worker never imports every model, so the whole registry must load before mapper setup
# (same reason as reply_tasks). Must stay before `from app.worker import app`.
import app.models  # noqa: F401
from app.db import get_engine
from app.mail.connection_contracts import NOTIFY_MAILBOX_EVENT_TASK_NAME, MailboxEvent
from app.notifications.mailbox_alerts import notify_mailbox_event
from app.worker import app

logger = logging.getLogger(__name__)

__all__ = ["NOTIFY_MAILBOX_EVENT_TASK_NAME", "notify_mailbox_event_task"]


def _session_factory() -> sessionmaker:
    """A session factory for one task run."""
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


@app.task(name=NOTIFY_MAILBOX_EVENT_TASK_NAME)
def notify_mailbox_event_task(
    mailbox_id: str, event: str, actor_user_id: str | None = None
) -> None:
    """Create the alerts for one mailbox event and commit them.

    An unknown event name is logged and ignored (not failed) so a job from a newer or older
    sender never loops in the retry queue.

    Args:
        mailbox_id: The `mailboxes` id, as text.
        event: A `MailboxEvent` value, as text.
        actor_user_id: The admin or user behind the event, as text; empty for system events.
    """
    try:
        parsed_event = MailboxEvent(event)
    except ValueError:
        logger.warning("notify_mailbox_event: unknown event %r ignored", event)
        return
    with _session_factory()() as session:
        added = notify_mailbox_event(
            session,
            uuid.UUID(mailbox_id),
            parsed_event,
            uuid.UUID(actor_user_id) if actor_user_id else None,
        )
        session.commit()
    # Ids and counts only: never names, addresses or notes in logs.
    logger.info("notify_mailbox_event: %d alerts for mailbox %s (%s)", added, mailbox_id, event)
