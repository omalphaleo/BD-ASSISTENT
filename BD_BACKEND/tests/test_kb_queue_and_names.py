"""Tests for how approval reaches the embedding job, and for names that must agree (M4-A1).

Needed because `content` may not import `ai`, so approval queues the job by task name and two
modules each hold a copy of that name and of the settings key; a drift would silently stop
embeddings. Also proves the job is queued once per item (queueing lock) with the item ID as its
only argument. Uses Procrastinate's in-memory connector, so no worker or database is involved.
"""

import uuid

import procrastinate
from procrastinate.testing import InMemoryConnector

from app.ai import contracts
from app.ai import tasks as ai_tasks
from app.content import knowledge
from app.worker import app as worker_app


def test_task_name_and_settings_key_agree_across_modules() -> None:
    """content, ai.tasks and ai.contracts all use the same task name and settings key."""
    assert knowledge.GENERATE_EMBEDDING_TASK_NAME == ai_tasks.GENERATE_EMBEDDING_TASK_NAME
    assert ai_tasks.GENERATE_EMBEDDING_TASK_NAME == "ai.generate_embedding"
    assert knowledge.EMBEDDING_MODEL_SETTING_KEY == contracts.SETTING_EMBEDDING_MODEL


def test_the_task_is_registered_with_three_attempts() -> None:
    """The worker app knows the task under its name, with the agreed retry limit."""
    task = worker_app.tasks[ai_tasks.GENERATE_EMBEDDING_TASK_NAME]

    assert task.retry_strategy is not None
    assert task.retry_strategy.max_attempts == ai_tasks.EMBEDDING_MAX_ATTEMPTS == 3


def test_queue_embedding_defers_by_name_once_per_item(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The job is queued by name with only the item ID; a second queue for it is refused."""
    connector = InMemoryConnector()
    monkeypatch.setattr(knowledge, "worker_app", procrastinate.App(connector=connector))
    item_id = uuid.uuid4()

    first = knowledge.queue_embedding(item_id)
    second = knowledge.queue_embedding(item_id)
    other = knowledge.queue_embedding(uuid.uuid4())

    assert (first, second, other) == (True, False, True)
    jobs = list(connector.jobs.values())
    assert len(jobs) == 2
    assert jobs[0]["task_name"] == "ai.generate_embedding"
    assert jobs[0]["args"] == {"item_id": str(item_id)}
    assert jobs[0]["queueing_lock"] == knowledge.embedding_queueing_lock(item_id)
