"""Tests of the per-mailbox poll lock on a real PostgreSQL (M6-A6).

Needed because two workers polling one mailbox at once would store or triage the same reply
twice; the lock (job_locks row, 10-minute expiry) is the guard, so its rules are tested one by one:
one holder, release, expiry takeover, and no freeing of another worker's lock. Data is synthetic.
"""

from datetime import timedelta

from factories.outreach import make_mailbox
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.clock import set_admin_offset
from app.core.models import JobLock
from app.mail.locks import (
    MAILBOX_LOCK_TTL,
    acquire_mailbox_lock,
    mailbox_lock_name,
    release_mailbox_lock,
)


def _lock_count(db: Session) -> int:
    """How many lock rows exist."""
    return db.scalar(select(func.count()).select_from(JobLock)) or 0


def test_a_second_worker_cannot_take_a_held_lock(db_session: Session) -> None:
    """While worker-a holds the mailbox, worker-b gets False and the row is unchanged."""
    mailbox = make_mailbox(db_session)
    assert acquire_mailbox_lock(db_session, mailbox.id, "worker-a") is True
    assert acquire_mailbox_lock(db_session, mailbox.id, "worker-b") is False
    lock = db_session.scalars(select(JobLock)).one()
    assert lock.locked_by == "worker-a"
    assert lock.name == mailbox_lock_name(mailbox.id)
    assert lock.expires_at - lock.locked_at == MAILBOX_LOCK_TTL


def test_release_frees_the_mailbox_for_the_next_worker(db_session: Session) -> None:
    """After the holder releases, the row is gone and another worker can acquire."""
    mailbox = make_mailbox(db_session)
    acquire_mailbox_lock(db_session, mailbox.id, "worker-a")
    release_mailbox_lock(db_session, mailbox.id, "worker-a")
    assert _lock_count(db_session) == 0
    assert acquire_mailbox_lock(db_session, mailbox.id, "worker-b") is True


def test_an_expired_lock_is_taken_over(db_session: Session) -> None:
    """A lock left by a crashed worker is reclaimed once its expiry has passed (not before)."""
    mailbox = make_mailbox(db_session)
    acquire_mailbox_lock(db_session, mailbox.id, "crashed")
    set_admin_offset(MAILBOX_LOCK_TTL - timedelta(minutes=1))
    assert acquire_mailbox_lock(db_session, mailbox.id, "worker-b") is False
    set_admin_offset(MAILBOX_LOCK_TTL + timedelta(minutes=1))
    assert acquire_mailbox_lock(db_session, mailbox.id, "worker-b") is True
    assert db_session.scalars(select(JobLock)).one().locked_by == "worker-b"


def test_release_never_frees_another_workers_lock(db_session: Session) -> None:
    """A worker whose lock expired and was taken over cannot delete the new holder's row."""
    mailbox = make_mailbox(db_session)
    acquire_mailbox_lock(db_session, mailbox.id, "worker-a")
    release_mailbox_lock(db_session, mailbox.id, "worker-b")
    assert _lock_count(db_session) == 1


def test_locks_of_different_mailboxes_are_independent(db_session: Session) -> None:
    """Holding one mailbox's lock does not block another mailbox."""
    first, second = make_mailbox(db_session), make_mailbox(db_session)
    assert acquire_mailbox_lock(db_session, first.id, "worker-a") is True
    assert acquire_mailbox_lock(db_session, second.id, "worker-b") is True
    assert _lock_count(db_session) == 2
