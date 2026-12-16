"""Asks Microsoft what became of a queue row a worker left in `sending` (M7-A5).

Needed because with Graph the "was it handed over?" answer lives in the mailbox, not in our
tables (spike 03, docs/decisions/03). `outreach/recovery.py` calls it, through `mail.senders`,
for every stuck row and acts on the verdict. This file only reads from Microsoft and decides what
the answer means; it never writes to the database, never commits and never sends, so recovery can
never create a second email (T-511: a draft that is still a draft is left for the normal pipeline,
which rechecks the recipient first). No token, address or mail text is logged or put in an error.
"""

import enum
from dataclasses import dataclass
from datetime import timedelta
from typing import Final

from sqlalchemy.orm import Session

from app.core.clock import now
from app.mail.connection_contracts import GraphError
from app.mail.contracts import SendResult
from app.mail.graph_client import GraphClient, GraphMessage
from app.mail.rendering import message_id_for
from app.outreach.models import Mailbox, OutreachMessage

# How long after the claim a row whose draft cannot be found anywhere may be re-created (T-513).
# Microsoft's Sent Items copy can appear late and spike 03 could not confirm how late, so a
# double "not found" earlier than this is not trusted: re-creating then could email a prospect
# twice. A guess to tune after the sandbox test (gate G5).
GRAPH_RECREATE_AFTER: Final = timedelta(minutes=60)


class RecoveryState(enum.StrEnum):
    """What recovery learned about a stuck row.

    Members:
        NO_DRAFT: The row never stored a draft id, so nothing was ever sent: safe to reset.
        SENT: Microsoft has the email as sent: finish the row, never send again.
        DRAFT: The stored draft exists and is unsent: reset the row, keep the id; the normal
            pipeline sends that same draft after its rechecks (T-511).
        MISSING: A draft id is stored but Microsoft has neither the draft nor a sent copy, and
            the claim is older than GRAPH_RECREATE_AFTER: safe to clear the id and re-create.
        UNKNOWN: No safe answer yet: Microsoft could not be asked (T-512), or it holds nothing
            but the claim is too young to trust that (T-513). Never guess; try again next run.
    """

    NO_DRAFT = "no_draft"
    SENT = "sent"
    DRAFT = "draft"
    MISSING = "missing"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class RecoveryVerdict:
    """The answer for one stuck row.

    Attributes:
        state: What was found.
        result: For `SENT`, the send result to record (Message-ID, conversation id, time).
        graph_message_id: For `SENT`, Microsoft's id of the sent message.
        draft_id: The draft id that was looked up; recovery applies the answer only if the row
            still holds this id when it locks the row (a live worker may have changed it).
    """

    state: RecoveryState
    result: SendResult | None = None
    graph_message_id: str | None = None
    draft_id: str | None = None


def _sent_verdict(
    message: OutreachMessage, found: GraphMessage, our_message_id: str, draft_id: str
) -> RecoveryVerdict:
    """A `SENT` verdict from the message Microsoft reported, falling back to our own values."""
    result = SendResult(
        message_id=found.internet_message_id or our_message_id,
        conversation_id=found.conversation_id or str(message.thread_id or ""),
        sent_at=found.sent_at or now(),
    )
    return RecoveryVerdict(
        RecoveryState.SENT, result=result, graph_message_id=found.id, draft_id=draft_id
    )


def lookup_graph_state(
    db: Session, message: OutreachMessage, client: GraphClient
) -> RecoveryVerdict:
    """Ask Microsoft what became of this row's email: by draft id first, then by Message-ID.

    The draft id (immutable id, spike 03) is the single object that can be sent once. If it is
    gone (the copy moved or Exchange has not shown it), Sent Items is searched by the repeatable
    Message-ID we set. A Graph failure is an answer too (`UNKNOWN`), never an exception, so one
    unreachable mailbox cannot stop recovery of the other rows.

    Args:
        db: Session used only to read the mailbox address.
        message: The stuck queue row.
        client: A client acting as the row's mailbox.

    Returns:
        The verdict; see `RecoveryState`.
    """
    draft_id = message.graph_draft_id
    if draft_id is None:
        return RecoveryVerdict(RecoveryState.NO_DRAFT)
    mailbox = db.get(Mailbox, message.mailbox_id)
    assert mailbox is not None  # RESTRICT parent of the queue row
    our_message_id = message_id_for(message.id, mailbox.address)
    try:
        current = client.get_message(draft_id)
        if current is not None:
            if current.is_draft:
                return RecoveryVerdict(RecoveryState.DRAFT, draft_id=draft_id)
            return _sent_verdict(message, current, our_message_id, draft_id)
        for found in client.list_sent_items(our_message_id):
            return _sent_verdict(message, found, our_message_id, draft_id)
    except GraphError:
        return RecoveryVerdict(RecoveryState.UNKNOWN, draft_id=draft_id)
    # Nothing anywhere. Trust that only once Microsoft has had time to show a late sent copy.
    assert message.claimed_at is not None  # a `sending` row always has it (table CHECK)
    if now() - message.claimed_at < GRAPH_RECREATE_AFTER:
        return RecoveryVerdict(RecoveryState.UNKNOWN, draft_id=draft_id)
    return RecoveryVerdict(RecoveryState.MISSING, draft_id=draft_id)
