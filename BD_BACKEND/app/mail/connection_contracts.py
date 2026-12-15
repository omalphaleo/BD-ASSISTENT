"""The frozen M7 contract between the Microsoft side (Developer A) and the gate side (Developer B).

Needed so both lanes of Milestone 7 can code against the same names before either lane's logic
exists: the provider and status enums, the Microsoft scopes, the typed Graph errors, the name of
the task that turns mailbox events into alerts, and the one token operation the approval service
needs (delete). Changed only by a pull request both developers approve (milestone/M7.md section 9).
Nothing here talks to Microsoft or encrypts anything.
"""

import enum
import uuid
from dataclasses import dataclass
from typing import Final

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.config import MailProvider, get_settings
from app.mail.models import MailboxToken
from app.outreach.models import MailboxConnectionStatus

__all__ = [
    "GRAPH_SCOPES",
    "NOTIFY_MAILBOX_EVENT_TASK_NAME",
    "GraphAuthError",
    "GraphError",
    "GraphPermanentError",
    "GraphThrottledError",
    "GraphTransientError",
    "MailProvider",
    "MailboxConnectionStatus",
    "MailboxEvent",
    "MailboxEventPayload",
    "delete_mailbox_token",
    "graph_enabled",
    "is_sendable",
]

# The only delegated Microsoft scopes the app ever requests (plan 13, T-470). Offline access is
# what yields the refresh token; Mail.ReadWrite is needed for drafts and Sent Items lookups.
GRAPH_SCOPES: Final = ("Mail.Send", "Mail.ReadWrite", "offline_access", "User.Read")

# Task that turns a mailbox event into an in-app and email alert. `mail` queues it by name and
# `notifications` registers it (built in M7-B4), because `mail` may not import `notifications`.
NOTIFY_MAILBOX_EVENT_TASK_NAME: Final = "notifications.notify_mailbox_event"


def graph_enabled() -> bool:
    """True when MAIL_PROVIDER=graph, i.e. real Microsoft mail and the Mailbox Approval Gate.

    In `mock` mode the gate is not applied and every M5/M6 behaviour is unchanged (T-471
    decisions 1 and 4).
    """
    return get_settings().mail_provider == MailProvider.GRAPH


def is_sendable(status: MailboxConnectionStatus) -> bool:
    """True only for `approved`: pending, rejected, revoked and unconnected mailboxes never send."""
    return status == MailboxConnectionStatus.APPROVED


class MailboxEvent(enum.StrEnum):
    """What happened to a mailbox connection, for the alert task (M7-B4)."""

    CONNECTED_PENDING = "connected_pending"  # a Rep connected; tell the admins
    APPROVED = "approved"  # tell the owner
    REJECTED = "rejected"  # tell the owner
    REVOKED = "revoked"  # tell the owner
    NEEDS_RECONNECT = "needs_reconnect"  # Microsoft consent failed; tell the owner


@dataclass(frozen=True)
class MailboxEventPayload:
    """The arguments of the alert task: ids and the event only, never an address or a token.

    Attributes:
        mailbox_id: The mailbox the event is about.
        event: What happened.
        actor_user_id: The admin who decided, or the user who connected; None for system events.
    """

    mailbox_id: uuid.UUID
    event: MailboxEvent
    actor_user_id: uuid.UUID | None = None


class GraphError(Exception):
    """A failed Microsoft call, already classified so callers never read raw HTTP details.

    The send path retries only when `retryable` is true (30 min, 4 h, 20 h, then Failed, D-097);
    a non-retryable error fails at once. The message never contains a token or a response body.

    Attributes:
        retryable: Whether trying again later can succeed.
        reason: A short machine-readable reason (lowercase letters, digits and underscores).
    """

    def __init__(self, reason: str, *, retryable: bool) -> None:
        super().__init__(reason)
        self.reason = reason
        self.retryable = retryable


class GraphAuthError(GraphError):
    """The mailbox's Microsoft access was refused (revoked consent, invalid grant): reconnect."""

    def __init__(self, reason: str = "reconnect_needed") -> None:
        super().__init__(reason, retryable=False)


class GraphPermanentError(GraphError):
    """Microsoft rejected the request for good (bad recipient, missing mailbox): do not retry."""

    def __init__(self, reason: str = "rejected_by_graph") -> None:
        super().__init__(reason, retryable=False)


class GraphThrottledError(GraphError):
    """Microsoft asked us to slow down (HTTP 429); retry after `retry_after_seconds` if known."""

    def __init__(self, retry_after_seconds: int | None = None) -> None:
        super().__init__("throttled", retryable=True)
        self.retry_after_seconds = retry_after_seconds


class GraphTransientError(GraphError):
    """A server error or network fault (5xx, timeout): worth retrying on the normal schedule."""

    def __init__(self, reason: str = "transient_failure") -> None:
        super().__init__(reason, retryable=True)


def delete_mailbox_token(db: Session, mailbox_id: uuid.UUID) -> bool:
    """Delete the stored refresh token of a mailbox (revoke and disconnect call this).

    Needs no encryption key, so it lives in the contract and the approval service (M7-B3) can use
    it before the token store (M7-A1) exists. Does not commit; the caller owns the transaction.

    Returns:
        True if a token row was deleted, False if the mailbox had none (so repeating is safe).
    """
    result = db.execute(delete(MailboxToken).where(MailboxToken.mailbox_id == mailbox_id))
    return bool(result.rowcount)
