"""Task that alerts people about mailbox connection events (stub, M7-B4).

Needed so the worker's import_paths lists this module once in M7-A0 and Developer B registers
`notifications.notify_mailbox_event` here later without touching shared files. The task name is
fixed in `app.mail.connection_contracts` (NOTIFY_MAILBOX_EVENT_TASK_NAME): `mail` queues it by name
because `mail` may not import `notifications`. Until M7-B4 this module holds no task.
"""
