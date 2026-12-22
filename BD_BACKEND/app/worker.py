"""Procrastinate app for the background worker process (M1: only the core sample job).

Needed so the PostgreSQL-backed job queue has an app object to run; the `worker` service
in docker-compose.yml applies the queue schema and then starts this app. Task modules are
listed in import_paths (app.core.tasks, app.imports.tasks, app.ai.tasks, app.campaigns.tasks
app.outreach.tasks, app.mail.tasks (M6-A6), app.notifications.reply_tasks and, holding only task
names until M6-B3, app.notifications.sla_tasks and, empty until M7-B4,
app.notifications.mailbox_tasks).

Start with:        procrastinate --app=app.worker.app worker
Apply queue schema: procrastinate --app=app.worker.app schema --apply
"""

import procrastinate

from app.config import get_settings

# get_settings() runs at import time, so the worker also fails fast without DATABASE_URL.
# Procrastinate needs a plain libpq URL, hence psycopg_conninfo instead of database_url.
# import_paths makes the worker import each tasks module so its tasks get registered. It is
# used instead of importing them here because tasks modules import `app` from this file.
app = procrastinate.App(
    connector=procrastinate.PsycopgConnector(conninfo=get_settings().psycopg_conninfo),
    import_paths=[
        "app.core.tasks",
        "app.imports.tasks",
        "app.ai.tasks",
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
