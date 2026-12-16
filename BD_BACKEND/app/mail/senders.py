"""Choose the sender and assemble the email of one queue row (M5-A6).

Needed so the send pipeline (M5-A7) has one call, `deliver_message`, that turns an approved
draft into a finished email and hands it to the right sender, without knowing which sender it is.
`get_sender` returns the MockSender, or the GraphSender when MAIL_PROVIDER=graph (M7-A4);
`prepare_graph_draft` is the graph-only step that stores the draft id before sending;
`recovery_verdict` and `record_recovered_send` answer crash recovery (M7-A5). Real sending
stays blocked until the M8 gate (D-081). Nothing here commits or checks eligibility: the send
pipeline rechecks everything and owns the transaction.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.campaigns.attachments import (
    AttachmentUnreadableError,
    attachments_for_step,
    read_attachment_bytes,
)
from app.campaigns.models import EmailDraft
from app.content.models import EmailStructureStep
from app.leads.models import PersonEmail
from app.mail.connection_contracts import graph_enabled
from app.mail.contracts import EmailAttachment, RenderedEmail, Sender, SendResult
from app.mail.graph_recovery import RecoveryState, RecoveryVerdict, lookup_graph_state
from app.mail.graph_sender import GraphSender, check_may_send, create_draft_for
from app.mail.graph_tokens import client_for_mailbox
from app.mail.mock import MockSender
from app.mail.models import MailThread, OutboxMessage
from app.mail.rendering import build_email, message_id_for, reply_subject
from app.mail.threads import (
    ThreadNotFoundError,
    conversation_id_of,
    earlier_message_ids,
    get_or_create_thread,
    record_message_id,
    require_thread,
)
from app.outreach.models import Mailbox, OutreachMessage


class EmailNotReadyError(Exception):
    """The email cannot be built yet: the draft has no text or subject, or a follow-up's first
    email was not sent (no thread). Not a technical failure: the caller decides what to do.
    """


def get_sender(db: Session, message: OutreachMessage) -> Sender:
    """The sender for this queue row: the MockSender, or Graph when MAIL_PROVIDER=graph (M7-A4).

    In mock mode nothing leaves the machine and nothing else changes. In graph mode the gates run
    first (approved mailbox, test recipient only until M8) and a refusal is an error, never a
    silent fall back to the mock, which would mark a row `sent` that no prospect received.

    Raises:
        GraphPermanentError: Graph mode and a gate refused the send (`mailbox_not_approved`,
            `recipient_not_allowed`); not retryable.
    """
    if not graph_enabled():
        return MockSender(db, message)
    mailbox = db.get(Mailbox, message.mailbox_id)
    address = db.get(PersonEmail, message.person_email_id)
    # Both are RESTRICT or CASCADE parents of the queue row, so they exist while it does.
    assert mailbox is not None
    assert address is not None
    check_may_send(db, mailbox, address.address)
    return GraphSender(db, message, client_for_mailbox(mailbox.id))


def prepare_graph_draft(db: Session, message: OutreachMessage) -> bool:
    """Create the Graph draft of a queue row and store its id on the row (graph mode only).

    The send pipeline calls this before `deliver_message` and commits afterwards, so the draft id
    is durable before anything is sent (crash window, spike 03, T-497). Does nothing in mock mode
    or when the row already has a draft (a retry or recovery re-enters here).

    Returns:
        True if a draft was created now, False if nothing was needed.

    Raises:
        EmailNotReadyError: See `prepare_email`.
        GraphError: A gate refused the send, or Graph failed (see `graph_sender.create_draft_for`).
    """
    if not graph_enabled() or message.graph_draft_id is not None:
        return False
    email = prepare_email(db, message)
    create_draft_for(db, message, email, client_for_mailbox(email.mailbox_id))
    return True


def _first_email_subject(db: Session, draft: EmailDraft) -> str:
    """The subject of the sequence's first email (follow-up drafts have none, M4-A4 decision 6)."""
    subject = db.scalars(
        select(EmailDraft.subject).where(
            EmailDraft.sequence_id == draft.sequence_id,
            EmailDraft.step == EmailStructureStep.FIRST_EMAIL,
        )
    ).first()
    if not subject or not subject.strip():
        raise EmailNotReadyError("The first email has no subject")
    return subject


def _load_attachments(
    db: Session, message: OutreachMessage, draft: EmailDraft
) -> tuple[EmailAttachment, ...]:
    """The campaign's files for this email: read at send time so pause and edits are honoured.

    Only the first email carries files. Each file is read from storage and checked against the
    hash recorded when it was uploaded, so a swapped or deleted file is never sent.

    Raises:
        EmailNotReadyError: A file is missing or no longer matches its approved hash.
    """
    step = 1 if draft.step == EmailStructureStep.FIRST_EMAIL else 2
    files = []
    try:
        for item in attachments_for_step(db, message.campaign_id, step):
            files.append(
                EmailAttachment(
                    filename=item.filename,
                    content_type=item.content_type,
                    content=read_attachment_bytes(item),
                    sha256=item.sha256,
                )
            )
    except AttachmentUnreadableError as error:
        raise EmailNotReadyError("An attached file is missing or changed") from error
    return tuple(files)


def prepare_email(db: Session, message: OutreachMessage) -> RenderedEmail:
    """Build the finished email of a queue row; step 1 creates the thread (decision 1).

    Safe to call again after a crash: the thread is found, the Message-ID is the same, and the
    row's own id is never listed among the earlier ids.

    Raises:
        EmailNotReadyError: No draft text or subject, or a follow-up whose thread does not exist
            or has no earlier Message-ID.
    """
    draft = db.get(EmailDraft, message.draft_id)
    mailbox = db.get(Mailbox, message.mailbox_id)
    address = db.get(PersonEmail, message.person_email_id)
    # These rows are CASCADE or RESTRICT parents of the queue row, so they always exist.
    assert draft is not None
    assert mailbox is not None
    assert address is not None
    if not draft.body or not draft.body.strip():
        raise EmailNotReadyError("The draft has no text")

    message_id = message_id_for(message.id, mailbox.address)
    if draft.step == EmailStructureStep.FIRST_EMAIL:
        subject = _first_email_subject(db, draft)
        thread = get_or_create_thread(db, message)
        earlier: tuple[str, ...] = ()
    else:
        subject = reply_subject(_first_email_subject(db, draft))
        try:
            thread = require_thread(db, message)
        except ThreadNotFoundError as error:
            raise EmailNotReadyError("The first email was not sent") from error
        earlier = tuple(i for i in earlier_message_ids(thread) if i != message_id)
        if not earlier:
            raise EmailNotReadyError("The thread has no earlier email")

    return build_email(
        attachments=_load_attachments(db, message, draft),
        mailbox_id=mailbox.id,
        mailbox_address=mailbox.address,
        to_address=address.address,
        subject=subject,
        body_text=draft.body,
        message_id=message_id,
        match_token=thread.match_token,
        conversation_id=conversation_id_of(thread.id),
        earlier_message_ids=earlier,
    )


def stored_send_result(db: Session, message: OutreachMessage) -> SendResult | None:
    """The result of an email already handed over for this queue row, or None.

    Used by crash recovery (outreach/recovery.py): a worker that died after the copy was stored
    but before the row was marked `sent` must finish the row, not send again. Outreach may not
    import `mail.models`, so the lookup lives here. In M7 the Graph sender answers the same
    question from Sent Items (plan section 11.3).
    """
    copy = db.scalars(
        select(OutboxMessage).where(OutboxMessage.outreach_message_id == message.id)
    ).one_or_none()
    if copy is None:
        return None
    return SendResult(
        message_id=copy.internet_message_id,
        conversation_id=str(message.thread_id or ""),
        sent_at=copy.created_at,
    )


def recovery_verdict(db: Session, message: OutreachMessage) -> RecoveryVerdict:
    """What became of a row left in `sending`: the one question crash recovery asks (M7-A5).

    Mock mode answers from our own Outbox copy (`stored_send_result`): a copy means `SENT`, no
    copy means nothing was handed over (`NO_DRAFT`, safe to reset). Graph mode asks Microsoft
    (`graph_recovery.lookup_graph_state`). Read-only: nothing is written or sent.
    """
    if graph_enabled():
        return lookup_graph_state(db, message, client_for_mailbox(message.mailbox_id))
    stored = stored_send_result(db, message)
    if stored is None:
        return RecoveryVerdict(RecoveryState.NO_DRAFT)
    return RecoveryVerdict(RecoveryState.SENT, result=stored)


def record_recovered_send(db: Session, message: OutreachMessage, verdict: RecoveryVerdict) -> None:
    """Keep what GraphSender would have kept for a send that recovery found already done.

    Stores Microsoft's message id on the row and the sent Message-ID and conversation id on the
    thread, so the follow-up steps can reply to it and reply matching works (see
    `GraphSender._finish`). Does nothing for a mock verdict (the stored copy is the record).
    No commit.
    """
    if verdict.graph_message_id is None or verdict.result is None:
        return
    message.graph_message_id = verdict.graph_message_id
    if message.thread_id is None:
        return
    thread = db.get(MailThread, message.thread_id)
    if thread is None:
        return
    record_message_id(db, thread, verdict.result.message_id)
    if thread.conversation_id is None and verdict.result.conversation_id:
        thread.conversation_id = verdict.result.conversation_id
    db.flush()


def deliver_message(db: Session, message: OutreachMessage) -> SendResult:
    """Build the email and hand it over: step 1 as a new conversation, steps 2 and 3 as replies.

    Raises:
        EmailNotReadyError: See `prepare_email`.
    """
    email = prepare_email(db, message)
    sender = get_sender(db, message)
    if email.in_reply_to is None:
        return sender.send(email)
    return sender.reply_in_thread(email)
