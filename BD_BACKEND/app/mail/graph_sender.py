"""GraphSender: sends the email of one queue row through Microsoft Graph (M7-A4).

Needed so the send pipeline can transmit real Microsoft 365 mail behind the same `Sender` seam the
MockSender uses (D-058): `senders.get_sender` returns it only in graph mode, and `deliver_message`
does not change. It follows the draft-then-send flow of docs/decisions/03 (M7-D6): the draft is
created first and its id committed by the send pipeline (`create_draft_for`), and only then is that
same draft sent (`GraphSender`), so a crash or a retry can never create a second email.
Never commits, never imports an HTTP client (the GraphClient does the calls) and never puts a
token, address or mail text into an error or a log line.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.clock import now
from app.mail.connection_contracts import (
    GraphError,
    GraphPermanentError,
    GraphTransientError,
    is_sendable,
)
from app.mail.contracts import RenderedEmail, SendResult
from app.mail.graph_client import MAX_INLINE_ATTACHMENT_BYTES, GraphClient, GraphMessage
from app.mail.models import MailThread
from app.mail.threads import record_message_id
from app.outreach.models import Mailbox, OutreachMessage, OutreachMessageStatus
from app.outreach.settings import read_test_recipients

# Machine-readable reasons (lowercase, digits, underscores: the GraphError contract). They end up
# in `send_attempts.error_class`, so they never carry an address or any mail text.
MAILBOX_NOT_APPROVED = "mailbox_not_approved"
RECIPIENT_NOT_ALLOWED = "recipient_not_allowed"
ATTACHMENT_TOO_LARGE = "attachment_too_large"
PARENT_MESSAGE_NOT_FOUND = "parent_message_not_found"
DRAFT_MISSING = "draft_missing"
DRAFT_NOT_FOUND = "draft_not_found"


def check_may_send(db: Session, mailbox: Mailbox, to_address: str) -> None:
    """Refuse a send the rules forbid, before any Graph call is made (fail closed).

    Two rules, in this order: only an `approved` mailbox sends (Mailbox Approval Gate, plan 11.4;
    B2 normally holds such rows earlier, this is the second line of defence), and until real
    sending is activated in M8 only the admin's test-recipient list may receive mail (D-081, D-103).

    Raises:
        GraphPermanentError: `mailbox_not_approved` or `recipient_not_allowed`; not retryable.
    """
    if not is_sendable(mailbox.connection_status):
        raise GraphPermanentError(MAILBOX_NOT_APPROVED)
    if to_address.strip().lower() not in read_test_recipients(db):
        raise GraphPermanentError(RECIPIENT_NOT_ALLOWED)


def _check_attachment_sizes(email: RenderedEmail) -> None:
    """Refuse a file Graph cannot take in one request before a draft exists (T-497 decision 3).

    Checked up front so a file that can never be sent does not leave an orphan draft behind.

    Raises:
        GraphPermanentError: `attachment_too_large` for a file over the inline limit.
    """
    if any(len(item.content) > MAX_INLINE_ATTACHMENT_BYTES for item in email.attachments):
        raise GraphPermanentError(ATTACHMENT_TOO_LARGE)


def _parent_graph_id(
    db: Session, message: OutreachMessage, email: RenderedEmail, client: GraphClient
) -> str:
    """The Graph id of the email this follow-up replies to (decision 3 of T-503).

    First the id stored on the previous sent step of the same person and campaign; if it is
    missing (a row finished by recovery before it was stored), a Sent Items lookup by the
    Message-ID the follow-up replies to.

    Raises:
        GraphPermanentError: `parent_message_not_found`; the sent mail is gone, so a retry cannot
            help and a fresh unthreaded email would be worse.
    """
    previous = db.scalars(
        select(OutreachMessage)
        .where(
            OutreachMessage.campaign_id == message.campaign_id,
            OutreachMessage.person_id == message.person_id,
            OutreachMessage.status == OutreachMessageStatus.SENT,
            OutreachMessage.id != message.id,
        )
        .order_by(OutreachMessage.sent_at.desc())
    ).first()
    if previous is not None and previous.graph_message_id:
        return previous.graph_message_id
    if email.in_reply_to is not None:
        for found in client.list_sent_items(email.in_reply_to):
            return found.id
    raise GraphPermanentError(PARENT_MESSAGE_NOT_FOUND)


def _store_conversation_id(
    db: Session, message: OutreachMessage, conversation_id: str | None
) -> None:
    """Keep Microsoft's conversation id on the thread (set once); reply matching reads it (M6)."""
    if not conversation_id or message.thread_id is None:
        return
    thread = db.get(MailThread, message.thread_id)
    if thread is not None and thread.conversation_id is None:
        thread.conversation_id = conversation_id
        db.flush()


def create_draft_for(
    db: Session, message: OutreachMessage, email: RenderedEmail, client: GraphClient
) -> None:
    """Create the Graph draft of a queue row and store its id on the row (no commit).

    The send pipeline commits right after this returns, so the id survives any later failure and
    crash recovery can ask Microsoft about it (spike 03). A follow-up becomes a reply draft so
    Graph builds the thread headers. Files are attached before the id is stored, so a stored draft
    is always complete.

    Raises:
        GraphPermanentError: A gate refused the send (see `check_may_send`), a file is too large,
            or the parent of a follow-up cannot be found.
        GraphError: Any Graph failure, already classified.
    """
    mailbox = db.get(Mailbox, message.mailbox_id)
    assert mailbox is not None  # RESTRICT parent of the queue row
    check_may_send(db, mailbox, email.to_address)
    _check_attachment_sizes(email)
    if email.in_reply_to is None:
        draft = client.create_draft(
            subject=email.subject,
            html_body=email.html_body,
            to_address=email.to_address,
            internet_message_id=email.message_id,
            match_token=email.match_token,
        )
    else:
        draft = client.create_reply_draft(
            _parent_graph_id(db, message, email, client),
            html_body=email.html_body,
            internet_message_id=email.message_id,
            match_token=email.match_token,
            to_address=email.to_address,
        )
    for item in email.attachments:
        client.add_attachment(
            draft.id, filename=item.filename, content_type=item.content_type, content=item.content
        )
    message.graph_draft_id = draft.id
    _store_conversation_id(db, message, draft.conversation_id)
    db.flush()


class GraphSender:
    """Implements `Sender` for one queue row: sends the draft the send pipeline already stored."""

    def __init__(self, db: Session, message: OutreachMessage, client: GraphClient) -> None:
        self._db = db
        self._message = message
        self._client = client

    def send(self, email: RenderedEmail) -> SendResult:
        """Send the stored draft of a first email (a new conversation).

        Raises:
            ValueError: The email is a reply (it has In-Reply-To); use `reply_in_thread`.
            GraphError: See `_send_stored_draft`.
        """
        if email.in_reply_to is not None:
            raise ValueError("A first email cannot carry In-Reply-To")
        return self._send_stored_draft(email)

    def reply_in_thread(self, email: RenderedEmail) -> SendResult:
        """Send the stored draft of a follow-up (a reply in the existing conversation).

        Raises:
            ValueError: The email has no In-Reply-To, so it would not stay in the thread.
            GraphError: See `_send_stored_draft`.
        """
        if email.in_reply_to is None:
            raise ValueError("A follow-up must carry In-Reply-To")
        return self._send_stored_draft(email)

    def _send_stored_draft(self, email: RenderedEmail) -> SendResult:
        """Send the row's draft once: a draft is sent, a sent one is only reported (decision 6).

        Re-entry is safe: after a failed or crashed attempt the draft id is already stored, and
        asking Microsoft first means the same draft is never sent twice and no second draft is
        ever created here.

        Raises:
            GraphPermanentError: `draft_missing`, the pipeline did not store a draft id first.
            GraphTransientError: `draft_not_found`, Microsoft has no such draft (yet); retried,
                and A5's recovery decides whether it is safe to re-create.
            GraphError: Any other classified failure.
        """
        draft_id = self._message.graph_draft_id
        if draft_id is None:
            raise GraphPermanentError(DRAFT_MISSING)
        current = self._client.get_message(draft_id)
        if current is None:
            raise GraphTransientError(DRAFT_NOT_FOUND)
        confirmed: GraphMessage | None = current
        if current.is_draft:
            self._client.send_draft(draft_id)
            confirmed = self._read_back(draft_id)
        return self._finish(draft_id, email, confirmed)

    def _read_back(self, draft_id: str) -> GraphMessage | None:
        """Best-effort read of the sent message (decision 5): any failure keeps our own values.

        Never raises: after Microsoft accepted the send, failing the row would invite a retry.
        """
        try:
            return self._client.get_message(draft_id)
        except GraphError:
            return None

    def _finish(
        self, draft_id: str, email: RenderedEmail, confirmed: GraphMessage | None
    ) -> SendResult:
        """Record the sent message on the row and thread and build the result.

        Uses Microsoft's Message-ID and sent time when the read-back supplied them, otherwise the
        ones we set and the clock.
        """
        message_id = (confirmed.internet_message_id if confirmed else None) or email.message_id
        sent_at = (confirmed.sent_at if confirmed else None) or now()
        self._message.graph_message_id = draft_id  # immutable id: unchanged by the move to Sent
        conversation_id = str(self._message.thread_id or "")
        if self._message.thread_id is not None:
            thread = self._db.get(MailThread, self._message.thread_id)
            if thread is not None:
                record_message_id(self._db, thread, message_id)
                conversation_id = thread.conversation_id or conversation_id
        self._db.flush()
        return SendResult(message_id=message_id, conversation_id=conversation_id, sent_at=sent_at)
