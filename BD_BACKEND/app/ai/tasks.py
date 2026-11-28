"""Procrastinate tasks of the ai module (empty until M4-A1).

Needed so app.worker can list this module in import_paths once in M4-0. M4-A1 adds the
generate_embedding task here as a thin wrapper over an idempotent service. The content module
cannot import ai, so approving a knowledge item queues the job by this task name.
"""

GENERATE_EMBEDDING_TASK_NAME = "ai.generate_embedding"
