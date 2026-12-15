"""Per-mailbox poll lock on the job_locks table (M6-A6).

Needed so two workers never poll the same mailbox at once (plan section 8: one lock per mailbox;
decision record 0002). The poll task takes the lock before reading a mailbox and always releases
it afterwards; a lock left by a crashed worker expires after MAILBOX_LOCK_TTL and is reclaimed.
"""

import uuid
from datetime import timedelta
from typing import Final

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.clock import now
from app.core.models import JobLock

# About three poll intervals (every 3 minutes): a crash heals within a few polls, and a poll that
# is merely slow is not cut off. A real Graph poll in M7 may revisit this value.
MAILBOX_LOCK_TTL: Final = timedelta(minutes=10)


def mailbox_lock_name(mailbox_id: uuid.UUID) -> str:
    """The `job_locks.name` that locks one mailbox's poll."""
    return f"poll_mailbox:{mailbox_id}"


def acquire_mailbox_lock(db: Session, mailbox_id: uuid.UUID, worker_id: str) -> bool:
    """Try to take the poll lock of one mailbox and commit the result.

    An expired lock row is removed first; the insert then wins only if no live row exists. The
    unique `name` makes the insert the single decision point, so two workers can never both win.
    The commit is part of the contract: other workers must see the lock at once, so call this
    with a session that holds no other uncommitted work.

    Args:
        db: A session of its own; this function commits it.
        mailbox_id: The mailbox to poll.
        worker_id: Identifier of the calling worker, stored as `locked_by`.

    Returns:
        True when the lock is now held by `worker_id`, False when another worker holds it.
    """
    name = mailbox_lock_name(mailbox_id)
    moment = now()
    db.execute(delete(JobLock).where(JobLock.name == name, JobLock.expires_at <= moment))
    acquired = db.execute(
        insert(JobLock)
        .values(
            name=name,
            locked_by=worker_id,
            locked_at=moment,
            expires_at=moment + MAILBOX_LOCK_TTL,
        )
        .on_conflict_do_nothing(index_elements=[JobLock.name])
        .returning(JobLock.id)
    ).first()
    db.commit()
    return acquired is not None


def release_mailbox_lock(db: Session, mailbox_id: uuid.UUID, worker_id: str) -> None:
    """Delete the lock row if `worker_id` still holds it, and commit.

    Only the holder's own row is deleted: if the lock expired and another worker took it over,
    this worker must not free the new holder's lock.
    """
    db.execute(
        delete(JobLock).where(
            JobLock.name == mailbox_lock_name(mailbox_id), JobLock.locked_by == worker_id
        )
    )
    db.commit()
