"""Shared vocabulary of the reply pipeline: inbound candidate, reply outcome and mail source.

Needed so Developer A (inbound pipeline) and Developer B (alerts, SLA, screens) of M6 can build
in parallel against fixed names and types, and so M7 can plug the Microsoft Graph source in
without touching the pipeline. Names and types only, no logic; frozen after M6-A0 (milestone/M6.md
section 9). The existing mail/contracts.py (Sender) is a different seam and stays untouched.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Final, Protocol

from sqlalchemy.orm import Session

from app.mail.models import BounceKind, ClassificationMethod, ReplyCategory
from app.outreach.models import Mailbox

# A queues this job by name after triage and B registers it, so mail never imports
# notifications (the module direction in ARCHITECTURE.md; guarded by test_m5_imports.py).
NOTIFY_REPLY_TASK_NAME: Final = "notifications.notify_reply"

# Setting row holding the confidence below which a reply becomes "unclear" (D-094). The default
# is the agreed 0.7; the admin may change it. Other reply settings (SLA) are not defined here
# because their rules are still open (U13).
REPLY_CONFIDENCE_THRESHOLD_KEY: Final = "replies.confidence_threshold"
DEFAULT_REPLY_CONFIDENCE_THRESHOLD: Final = Decimal("0.7")


@dataclass(frozen=True)
class InboundCandidate:
    """One received email as a MailSource reports it, before it is matched or stored.

    Nothing here is persisted until the pipeline has matched it to an app-sent thread
    (D-016); unmatched candidates are dropped without being stored.
    """

    mailbox_id: uuid.UUID
    internet_message_id: str  # the sender's Message-ID; with the mailbox it makes a poll idempotent
    from_address: str
    subject: str
    body_text: str
    received_at: datetime
    in_reply_to: str | None = None
    references: tuple[str, ...] = ()
    conversation_id: str | None = None
    match_token: str | None = None  # value of the X-Alphaleo-Match header, when present
    is_simulated: bool = False  # True for a reply made with the mock "Simulate reply" screen


@dataclass(frozen=True)
class ReplyOutcome:
    """What the pipeline did with one candidate; B's alert and SLA code reads this.

    `inbound_message_id` is None when nothing was stored (unmatched mail, or the unsubscribe
    exception of D-080). `category` and `method` are None when no classification was made.
    """

    inbound_message_id: uuid.UUID | None
    category: ReplyCategory | None
    method: ClassificationMethod | None
    stopped_sequence: bool = False
    opted_out: bool = False
    bounce: BounceKind | None = None
    needs_rep_attention: bool = False  # unclear or unclassified: the rep must label it (D-094)


class MailSource(Protocol):
    """Where inbound mail comes from: an empty mock now, Microsoft Graph in M7."""

    def poll(self, mailbox: Mailbox) -> list[InboundCandidate]:
        """Return the mail that arrived in one mailbox since the last poll."""
        ...


class UnmatchedUnsubscribeAlert(Protocol):
    """Tells a person about an "Unsubscribe" email whose sender matches no lead (D-080).

    It receives only what may be kept of an unmatched email (D-016): never its subject or body.
    """

    def __call__(
        self,
        db: Session,
        *,
        mailbox_id: uuid.UUID,
        internet_message_id: str,
        sender_address: str,
        received_at: datetime,
    ) -> int:
        """Add the alert in the caller's transaction, once per email; return how many."""
        ...


# Filled by notifications at import time, because mail must not import notifications. A direct
# call rather than a queued job, so the address never lands in job arguments or worker logs.
_unmatched_unsubscribe_alerts: list[UnmatchedUnsubscribeAlert] = []


def register_unmatched_unsubscribe_alert(alert: UnmatchedUnsubscribeAlert) -> None:
    """Set the one handler that `alert_unmatched_unsubscribe` calls."""
    _unmatched_unsubscribe_alerts[:] = [alert]


def alert_unmatched_unsubscribe(db: Session, candidate: InboundCandidate) -> None:
    """Hand an unmatched unsubscribe email to the registered handler.

    Raises:
        RuntimeError: No handler is registered. The poll then rolls back and reads the mail
            again, so the request is never dropped silently.
    """
    if not _unmatched_unsubscribe_alerts:
        raise RuntimeError("No handler for unmatched unsubscribe emails is registered")
    _unmatched_unsubscribe_alerts[0](
        db,
        mailbox_id=candidate.mailbox_id,
        internet_message_id=candidate.internet_message_id,
        sender_address=candidate.from_address.strip().lower(),
        received_at=candidate.received_at,
    )
