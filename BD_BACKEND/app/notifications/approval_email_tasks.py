"""Procrastinate job that emails the admins about one approval request (rep's mailbox).

Needed so the request endpoints never wait for Microsoft: they queue this job by name after
committing, and the worker sends. A thin wrapper over approval_email.deliver_approval_emails();
a retry is safe because admins already emailed are recorded and skipped. Only ids travel in the
job; the note and names are read from the database at send time.
"""

import logging
import uuid

from procrastinate import RetryStrategy
from sqlalchemy.orm import sessionmaker

# The worker never imports every model, so the whole registry must load before mapper setup
# (same reason as mailbox_tasks). Must stay before `from app.worker import app`.
import app.models  # noqa: F401
from app.db import get_engine
from app.notifications.approval_email import (
    SEND_APPROVAL_EMAIL_TASK_NAME,
    ApprovalKind,
    deliver_approval_emails,
)
from app.worker import app

logger = logging.getLogger(__name__)

# Temporary Graph problems (throttling, timeouts) are retried a few times, a minute apart.
RETRY_ATTEMPTS = 5
RETRY_WAIT_SECONDS = 60


@app.task(
    name=SEND_APPROVAL_EMAIL_TASK_NAME,
    retry=RetryStrategy(max_attempts=RETRY_ATTEMPTS, wait=RETRY_WAIT_SECONDS),
)
def send_approval_email_task(
    kind: str,
    campaign_id: str,
    rep_id: str,
    request_key: str,
    detail_id: str | None = None,
) -> None:
    """Send the approval email to each admin that has not received it yet.

    An unknown `kind` is logged and ignored (not failed) so a job from another version never
    loops in the retry queue.
    """
    try:
        parsed_kind = ApprovalKind(kind)
    except ValueError:
        logger.warning("send_approval_email: unknown kind %r ignored", kind)
        return
    with sessionmaker(bind=get_engine(), expire_on_commit=False)() as session:
        sent = deliver_approval_emails(
            session,
            parsed_kind,
            uuid.UUID(campaign_id),
            uuid.UUID(rep_id),
            request_key,
            uuid.UUID(detail_id) if detail_id else None,
        )
    # Ids and counts only: never names, addresses or notes in logs.
    logger.info("send_approval_email: %d emails for request %s", sent, request_key)
