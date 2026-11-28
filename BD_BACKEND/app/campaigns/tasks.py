"""Procrastinate tasks of the campaigns module (empty until M4-B3).

Needed so app.worker can list this module in import_paths once in M4-0. M4-B3 adds the
draft_sequence task here: one job per lead, a queueing lock keyed on the sequence, a thin wrapper
over an idempotent service.
"""

DRAFT_SEQUENCE_TASK_NAME = "campaigns.draft_sequence"
