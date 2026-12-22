"""Procrastinate app for the background worker process (M1: only the core sample job).

Needed so the PostgreSQL-backed job queue has an app object to run; the `worker` service
in docker-compose.yml applies the queue schema and then starts this app. Task modules are
listed in import_paths (app.core.tasks, app.imports.tasks, app.ai.tasks, app.ai.knowledge_tasks
(T-607), app.campaigns.tasks app.outreach.tasks, app.mail.tasks (M6-A6),
app.notifications.reply_tasks and, holding only task names until M6-B3,
app.notifications.sla_tasks and, empty until M7-B4, app.notifications.mailbox_tasks).

A task module may also register a start-up hook (`add_startup_hook`, T-666): the worker runs it
once before it takes jobs, which is how knowledge jobs cut off by the last restart are resumed.

Start with:        procrastinate --app=app.worker.app worker
Apply queue schema: procrastinate --app=app.worker.app schema --apply
"""

import logging
from collections.abc import Awaitable, Callable
from typing import Any

import procrastinate

from app.config import get_settings

logger = logging.getLogger(__name__)

StartupHook = Callable[[procrastinate.App], Awaitable[object]]


class WorkerApp(procrastinate.App):
    """A Procrastinate app that runs registered hooks when its worker starts (T-666).

    Procrastinate has no start-up event of its own, and a hook registered by the task module keeps
    this file free of imports from the feature modules.
    """

    def __init__(self, **kwargs: Any) -> None:
        """Same arguments as `procrastinate.App`."""
        super().__init__(**kwargs)
        self.startup_hooks: list[StartupHook] = []

    def add_startup_hook(self, hook: StartupHook) -> None:
        """Run `hook(app)` once each time a worker starts."""
        self.startup_hooks.append(hook)

    async def run_worker_async(self, **kwargs: Any) -> None:
        """Run the start-up hooks (the connector is already open), then the worker.

        A failing hook is logged and never stops the worker from starting.
        """
        self.perform_import_paths()  # the task modules register their hooks on import
        for hook in self.startup_hooks:
            try:
                await hook(self)
            except Exception:  # noqa: BLE001 - the worker must start even if a hook fails
                logger.exception("worker start-up hook failed")
        await super().run_worker_async(**kwargs)


# get_settings() runs at import time, so the worker also fails fast without DATABASE_URL.
# Procrastinate needs a plain libpq URL, hence psycopg_conninfo instead of database_url.
# import_paths makes the worker import each tasks module so its tasks get registered. It is
# used instead of importing them here because tasks modules import `app` from this file.
app = WorkerApp(
    connector=procrastinate.PsycopgConnector(conninfo=get_settings().psycopg_conninfo),
    import_paths=[
        "app.core.tasks",
        "app.imports.tasks",
        "app.ai.tasks",
        "app.ai.knowledge_tasks",  # T-607: knowledge source pipeline
        "app.campaigns.tasks",
        "app.outreach.tasks",
        # M6: reply pipeline (A6), alerts (B1); sla_tasks holds names only until B3.
        "app.mail.tasks",
        "app.notifications.reply_tasks",
        "app.notifications.sla_tasks",
        # M7: mailbox connection alerts (B4); holds no task until M7-B4.
        "app.notifications.mailbox_tasks",
        # Rep-to-admin approval request emails, sent from the rep's mailbox.
        "app.notifications.approval_email_tasks",
        # Email copy of every other in-app alert, swept every minute (T-626).
        "app.notifications.alert_email_tasks",
    ],
)
