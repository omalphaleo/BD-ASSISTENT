"""Poll one mailbox, store matched replies, and triage a stored reply (M6-A6).

Needed so the reply pipeline runs without a person: the poll task (mail/tasks.py) calls
poll_mailbox() for each active mailbox and queues a triage job for every reply that still waits;
the triage job calls triage_stored_reply(). Both are plain services over the pieces built in
M6-A1 to A5 (source, ingest, triage, actions), so the task wrappers stay thin. The M7 Graph source
plugs in through `MailSource` and changes nothing here.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Final

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.compliance.opt_outs import OptOutEmailError
from app.compliance.reply_opt_outs import opt_out_recorded_since
from app.config import Settings
from app.core.clock import now
from app.mail.inbound import IngestKind, ingest_candidate
from app.mail.models import BounceRecord, InboundMessage, ReplyClassification
from app.mail.reply_actions import apply_reply_outcome, apply_unsubscribe_exception
from app.mail.reply_contracts import (
    InboundCandidate,
    MailSource,
    ReplyOutcome,
    alert_unmatched_unsubscribe,
)
from app.mail.triage import TriageProvider, triage_inbound
from app.mail.unsubscribe_inbox import store_unsubscribe_in_inbox
from app.outreach.models import Mailbox

logger = logging.getLogger(__name__)

# The catch-up sweep only looks at recently stored replies, so a reply that always fails stops
# being queued after a week and stays visible in the logs (M6-A6 decision 8).
UNTRIAGED_SWEEP_WINDOW: Final = timedelta(days=7)
# Bounds the triage jobs queued per poll; the rest wait for the next poll three minutes later.
MAX_TRIAGE_JOBS_PER_POLL: Final = 200


@dataclass(frozen=True)
class PollResult:
    """What one poll of one mailbox did; counts only, never lead data."""

    stored: int
    duplicates: int
    unmatched: int
    unsubscribe_exceptions: int
    pending_triage: tuple[uuid.UUID, ...]  # stored replies still waiting for triage
    new_unsubscribes: tuple[uuid.UUID, ...] = ()  # Inbox entries whose alert is still due


def find_untriaged_replies(db: Session, mailbox_id: uuid.UUID) -> list[uuid.UUID]:
    """Ids of this mailbox's recently stored replies with no classification and no bounce record.

    This is the self-healing sweep (decision 2): a crash between storing a reply and queueing its
    triage job leaves such a row, and the next poll queues it again. Oldest first.
    """
    cutoff = now() - UNTRIAGED_SWEEP_WINDOW
    rows = db.scalars(
        select(InboundMessage.id)
        .where(
            InboundMessage.mailbox_id == mailbox_id,
            InboundMessage.created_at >= cutoff,
            ~exists().where(ReplyClassification.inbound_message_id == InboundMessage.id),
            ~exists().where(BounceRecord.inbound_message_id == InboundMessage.id),
        )
        .order_by(InboundMessage.created_at, InboundMessage.id)
        .limit(MAX_TRIAGE_JOBS_PER_POLL)
    )
    return list(rows)


def _show_in_inbox(db: Session, candidate: InboundCandidate) -> uuid.UUID | None:
    """Add the unsubscribe email to the Inbox without ever endangering its opt-out."""
    try:
        # A savepoint, so a failure here leaves the saved opt-out and the rest of the poll.
        with db.begin_nested():
            return store_unsubscribe_in_inbox(db, candidate)
    except Exception as error:  # noqa: BLE001 - the opt-out must be committed whatever fails
        # Ids and the error class only: never the address or any email text.
        logger.error(
            "poll %s: could not show an unsubscribe email in the Inbox: %s",
            candidate.mailbox_id,
            type(error).__name__,
        )
        return None


def poll_mailbox(db: Session, mailbox: Mailbox, source: MailSource) -> PollResult:
    """Read the mailbox's new mail, store matched replies once, and list replies awaiting triage.

    Unmatched mail is dropped without being stored (D-016). The D-080 email ("Unsubscribe" from
    a lead's address or one we emailed, matching no thread) opts the sender out here by fixed
    rule, and is then added to the Inbox when an email this mailbox sent matches it; it needs no
    triage. The same email from a sender matching nobody opts no one out and raises a bell alert
    instead, in this transaction. The commit comes before the sweep so that a queued triage job
    can always see its stored row. The M7 delta cursor lives inside the Graph source, not here.

    Args:
        db: Session of this poll; this function commits it.
        mailbox: The mailbox to poll.
        source: Where its mail comes from (`get_mail_source`).

    Returns:
        Counts and the ids of the replies that still need triage (new and earlier misses).
    """
    counts = {kind: 0 for kind in IngestKind}
    shown: list[uuid.UUID] = []
    for candidate in source.poll(mailbox):
        result = ingest_candidate(db, candidate)
        counts[result.kind] += 1
        if result.kind is IngestKind.UNMATCHED_UNSUBSCRIBE:
            alert_unmatched_unsubscribe(db, candidate)
        if result.kind is IngestKind.UNSUBSCRIBE_EXCEPTION:
            # Asked before the opt-out is saved: an email acted on earlier is not added to the
            # Inbox, so a resync never backfills old ones.
            is_new = not opt_out_recorded_since(
                db, candidate.from_address.strip().lower(), candidate.received_at
            )
            try:
                # A savepoint, so one unusable sender address cannot undo the rest of the poll.
                with db.begin_nested():
                    apply_unsubscribe_exception(db, candidate)
            except OptOutEmailError:
                logger.warning("poll %s: unsubscribe email with an unusable sender", mailbox.id)
            else:
                reply_id = _show_in_inbox(db, candidate) if is_new else None
                if reply_id is not None:
                    shown.append(reply_id)
    db.commit()
    return PollResult(
        stored=counts[IngestKind.STORED],
        duplicates=counts[IngestKind.DUPLICATE],
        unmatched=counts[IngestKind.UNMATCHED] + counts[IngestKind.UNMATCHED_UNSUBSCRIBE],
        unsubscribe_exceptions=counts[IngestKind.UNSUBSCRIBE_EXCEPTION],
        pending_triage=tuple(find_untriaged_replies(db, mailbox.id)),
        new_unsubscribes=tuple(shown),
    )


def triage_stored_reply(
    db: Session,
    inbound_message_id: uuid.UUID,
    *,
    provider: TriageProvider | None,
    settings: Settings,
) -> ReplyOutcome | None:
    """Triage one stored reply, apply its effects and commit them.

    Safe to run twice for the same reply: triage returns the stored result and the actions look
    their rows up before writing (M6-A5), so a retried job changes nothing.

    Args:
        db: Session of this job; this function commits it.
        inbound_message_id: The stored reply.
        provider: The AI provider, or None when it could not be built (gives `unclassified`).
        settings: App settings.

    Returns:
        The outcome, or None when the reply no longer exists (for example after erase-person).
    """
    inbound = db.get(InboundMessage, inbound_message_id)
    if inbound is None:
        return None
    outcome = apply_reply_outcome(
        db, inbound, triage_inbound(db, inbound, provider=provider, settings=settings)
    )
    db.commit()
    return outcome
