"""Tests for queueing knowledge jobs again after a worker restart (T-666).

Needed because a killed worker leaves its job "doing" for ever: only a dead worker's knowledge
job may be queued again, once, at most five times per source, and the resumed run must not redo
saved work. Procrastinate's in-memory connector stands in for the queue (workers, heartbeats and
jobs); the database is real PostgreSQL and a fake provider stands in for Groq.
"""

import asyncio
import uuid
from collections.abc import Callable
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path
from typing import Any

import procrastinate
import pytest
from procrastinate.testing import InMemoryConnector
from procrastinate.utils import utcnow
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session
from test_kb_pacing_resume import SENTENCES, _pinned, _sections
from test_kb_pipeline import RuleProvider, _run, _text_source

from app.ai import knowledge_tasks
from app.ai.knowledge_recovery import (
    ADVISORY_LOCK_KEY,
    MAX_RESTARTS,
    RESTART_LIMIT_MESSAGE,
    STALLED_AFTER_SECONDS,
    ResumeResult,
    resume_stalled_jobs,
)
from app.content.models import (
    KnowledgeCandidate,
    KnowledgeChunk,
    KnowledgeSource,
    KnowledgeSourceStatus,
)
from app.imports.storage import LocalDiskStorage
from app.worker import app as worker_app

TASK = knowledge_tasks.PROCESS_SOURCE_TASK_NAME
DEAD_FOR = timedelta(seconds=STALLED_AFTER_SECONDS + 1)


class Queue:
    """An in-memory job queue with helpers to put a job on a live or dead worker."""

    def __init__(self) -> None:
        self.connector = InMemoryConnector()
        self.app = procrastinate.App(connector=self.connector)

    def running_job(
        self, task_name: str = TASK, *, silent_for: timedelta = DEAD_FOR, **kwargs: Any
    ) -> int:
        """Defer a job and let a worker take it; the worker's heartbeat is `silent_for` old."""

        async def _start() -> int:
            job_id = await self.app.configure_task(name=task_name).defer_async(**kwargs)
            worker_id = await self.app.job_manager.register_worker()
            await self.app.job_manager.fetch_job(queues=None, worker_id=worker_id)
            self.connector.workers[worker_id] = utcnow() - silent_for
            return job_id

        return asyncio.run(_start())

    def waiting(self) -> list[dict[str, Any]]:
        """The arguments of every job waiting to run."""
        return [job["args"] for job in self.connector.jobs.values() if job["status"] == "todo"]

    def status(self, job_id: int) -> str:
        """The status of one job."""
        return self.connector.jobs[job_id]["status"]


def _sessions(db: Session) -> Callable[[], Any]:
    """Hand the test's rolled-back session to the recovery without closing it."""
    return lambda: nullcontext(db)


def _resume(queue: Queue, db: Session) -> ResumeResult:
    """One recovery check."""
    return asyncio.run(resume_stalled_jobs(queue.app, _sessions(db)))


def _stuck_source(db: Session) -> KnowledgeSource:
    """A source whose job was cut off while it was being processed."""
    source = _text_source(db, _sections(SENTENCES))
    source.status = KnowledgeSourceStatus.EXTRACTING
    db.commit()
    return source


@pytest.fixture
def storage(tmp_path: Path) -> LocalDiskStorage:
    """A temporary folder standing in for UPLOAD_DIR/knowledge."""
    return LocalDiskStorage(tmp_path / "knowledge")


def test_the_check_runs_at_worker_start_and_every_five_minutes() -> None:
    """The start-up hook and the periodic task are registered on the worker app."""
    worker_app.perform_import_paths()

    crons = {key[0]: task.cron for key, task in worker_app.periodic_registry.periodic_tasks.items()}

    assert crons[knowledge_tasks.RESUME_JOBS_TASK_NAME] == "*/5 * * * *"
    assert knowledge_tasks.resume_on_startup in worker_app.startup_hooks


def test_a_job_of_a_silent_worker_is_queued_again_once(db_session: Session) -> None:
    """The dead job is closed, one replacement waits, and a second check adds nothing."""
    queue = Queue()
    source_id = str(uuid.uuid4())
    job_id = queue.running_job(source_id=source_id, continuation=2)

    first = _resume(queue, db_session)
    second = _resume(queue, db_session)

    assert (first, second) == (ResumeResult(resumed=1), ResumeResult())
    assert queue.status(job_id) == "failed"
    assert queue.waiting() == [{"source_id": source_id, "continuation": 2, "restarts": 1}]


def test_a_job_whose_worker_is_gone_is_queued_again(db_session: Session) -> None:
    """A worker that was removed from the queue's worker list counts as gone."""
    queue = Queue()
    queue.running_job(source_id=str(uuid.uuid4()))
    queue.connector.workers.clear()

    assert _resume(queue, db_session) == ResumeResult(resumed=1)


def test_a_live_workers_job_and_other_job_types_are_never_touched(db_session: Session) -> None:
    """A recent heartbeat protects the job; a dead email send stays as it is."""
    queue = Queue()
    alive = queue.running_job(source_id=str(uuid.uuid4()), silent_for=timedelta(seconds=60))
    send = queue.running_job("outreach.send_message", message_id=str(uuid.uuid4()))

    assert _resume(queue, db_session) == ResumeResult()
    assert (queue.status(alive), queue.status(send)) == ("doing", "doing")
    assert queue.waiting() == []


def test_only_one_worker_checks_at_a_time(db_session: Session, migrated_engine: Engine) -> None:
    """While a second connection holds the lock nothing is queued; afterwards the job is."""
    queue = Queue()
    job_id = queue.running_job(source_id=str(uuid.uuid4()))

    # Advisory locks belong to one database, so the other worker must be on the test database.
    with migrated_engine.connect() as other:
        other.execute(select(func.pg_advisory_xact_lock(ADVISORY_LOCK_KEY)))
        blocked = _resume(queue, db_session)
        status_while_blocked = queue.status(job_id)

    assert (blocked, status_while_blocked) == (ResumeResult(), "doing")
    assert _resume(queue, db_session) == ResumeResult(resumed=1)
    assert queue.status(job_id) == "failed"


def test_the_lock_is_released_when_the_check_raises(
    migrated_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A check that fails half-way leaves the lock free for the next worker."""
    queue = Queue()

    async def broken(**_kwargs: Any) -> None:
        raise RuntimeError("queue unreachable")

    monkeypatch.setattr(queue.app.job_manager, "get_stalled_jobs", broken)

    # Real sessions, one connection each, as in the worker; nothing is written.
    with pytest.raises(RuntimeError):
        asyncio.run(resume_stalled_jobs(queue.app, lambda: Session(migrated_engine)))

    with migrated_engine.connect() as other:
        assert other.scalar(select(func.pg_try_advisory_xact_lock(ADVISORY_LOCK_KEY))) is True


def test_after_five_restarts_the_source_is_failed_with_a_note(db_session: Session) -> None:
    """The sixth interruption queues nothing and leaves a failed source that can be retried."""
    queue = Queue()
    source = _stuck_source(db_session)
    job_id = queue.running_job(source_id=str(source.id), restarts=MAX_RESTARTS)

    result = _resume(queue, db_session)

    assert result == ResumeResult(failed=1)
    assert queue.waiting() == []
    assert queue.status(job_id) == "failed"
    db_session.refresh(source)
    assert source.status is KnowledgeSourceStatus.FAILED
    assert source.error_message == RESTART_LIMIT_MESSAGE


def test_a_finished_source_is_not_failed_by_the_restart_limit(db_session: Session) -> None:
    """A job cut off after its source became ready only has its job closed."""
    queue = Queue()
    source = _stuck_source(db_session)
    source.status = KnowledgeSourceStatus.READY
    db_session.commit()
    queue.running_job(source_id=str(source.id), restarts=MAX_RESTARTS)

    _resume(queue, db_session)

    db_session.refresh(source)
    assert source.status is KnowledgeSourceStatus.READY


class _Killed(BaseException):
    """Stands in for the worker process dying in the middle of a model call."""


def test_a_run_after_a_kill_continues_from_saved_progress(
    db_session: Session, storage: LocalDiskStorage
) -> None:
    """Saved chunks are not analysed again, nothing is duplicated, and the status is `chunked`."""
    source = _text_source(db_session, _sections(SENTENCES))
    proofs = {name: [text] for name, text in SENTENCES.items()}

    class Dies(RuleProvider):
        """Answers four calls (two chunks extracted and judged), then the worker dies."""

        def generate(self, **kwargs: Any) -> Any:
            if len(self.calls) == 4:
                raise _Killed
            return super().generate(**kwargs)

    seen: set[KnowledgeSourceStatus] = set()

    class Watching(RuleProvider):
        """Records the source status at every call."""

        def generate(self, **kwargs: Any) -> Any:
            seen.add(source.status)
            return super().generate(**kwargs)

    with pytest.raises(_Killed):
        _run(db_session, source, Dies(proofs), storage, **_pinned(knowledge_judge_batch_size=1))
    db_session.rollback()
    second = Watching(proofs)
    _run(db_session, source, second, storage, **_pinned(knowledge_judge_batch_size=1))

    assert len(second.extract_calls()) == 3
    assert seen == {KnowledgeSourceStatus.CHUNKED}
    assert db_session.scalar(select(func.count()).select_from(KnowledgeChunk)) == 5
    assert db_session.scalar(select(func.count()).select_from(KnowledgeCandidate)) == 5
