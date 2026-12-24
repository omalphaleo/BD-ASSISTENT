"""Choose the sender and assemble the email of one queue row (M5-A6).

Needed so the send pipeline (M5-A7) has one call, `deliver_message`, that turns an approved
draft into a finished email and hands it to the right sender, without knowing which sender it is.
`get_sender` returns the MockSender, or the GraphSender when MAIL_PROVIDER=graph (M7-A4);
`prepare_graph_draft` is the graph-only step that stores the draft id before sending;
`recovery_verdict` and `record_recovered_send` answer crash recovery (M7-A5). Real sending
stays blocked until the M8 gate (D-081). Nothing here commits or checks eligibility: the send
pipeline rechecks everything and owns the transaction. T-523: prepare_email also loads the
company details and the rep's name and hands them to the pure renderer as plain data, so the
signature (logo, links, tagline) is built at send time and never stored in the draft.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.campaigns.attachments import (
    AttachmentUnreadableError,
    attachments_for_step,
    read_attachment_bytes,
)
from app.campaigns.drafting import SIGNATURE_COMPANY_LINE, rep_display_name
from app.campaigns.models import Campaign, EmailDraft
from app.config import get_settings
from app.content.company_profile import read_company_profile
from app.content.company_rules import signature_title_line
from app.content.models import EmailStructureStep
from app.core.models import User
from app.leads.models import PersonEmail
from app.mail.connection_contracts import graph_enabled
from app.mail.contracts import EmailAttachment, RenderedEmail, Sender, SendResult
from app.mail.graph_recovery import RecoveryState, RecoveryVerdict, lookup_graph_state
from app.mail.graph_sender import GraphSender, check_may_send, create_draft_for
from app.mail.graph_tokens import client_for_mailbox
from app.mail.mock import MockSender
from app.mail.models import MailThread, OutboxMessage
from app.mail.rendering import (
    build_email,
    message_id_for,
    open_tracking_logo_url,
    reply_subject,
)
from app.mail.signature import SignatureData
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


def sent_email_text(db: Session, message: OutreachMessage) -> tuple[str, str] | None:
    """Subject and body of a sent queue row, rebuilt from its draft (without the signature).

    Needed where no copy was kept: real sends store none. None when the draft has no subject.
    """
    draft = db.get(EmailDraft, message.draft_id)
    assert draft is not None  # CASCADE parent of the queue row
    try:
        subject = _first_email_subject(db, draft)
    except EmailNotReadyError:
        return None
    if draft.step != EmailStructureStep.FIRST_EMAIL:
        subject = reply_subject(subject)
    return subject, draft.body or ""


def signature_data_for_owner(db: Session, owner: User) -> SignatureData:
    """The plain values of the company signature for a campaign owner (T-523, T-527).

    The one place that turns the owner and the admin-edited company details into signature data,
    shared by sending (`_signature_data`) and the recipient preview (mail/draft_preview.py) so
    the two cannot drift. Reads only: the company details are never seeded or written here.
    """
    profile = read_company_profile(db)
    return SignatureData(
        rep_name=rep_display_name(owner),
        title_line=signature_title_line(profile.default_title, SIGNATURE_COMPANY_LINE),
        website=profile.website,
        linkedin_url=profile.linkedin_url,
        location=profile.location,
        tagline=profile.tagline,
        logo_url=profile.logo_url,
    )


def _signature_data(db: Session, message: OutreachMessage) -> SignatureData | None:
    """The company signature for this email (T-523), read at send time.

    The rep is the campaign owner (the same person whose name the draft was signed with) and
    the company details come from the admin-edited setting, so a changed logo or tagline reaches
    every email sent afterwards, approved drafts included. Returns None (the body is sent as
    stored) when the campaign or its owner cannot be found.
    """
    campaign = db.get(Campaign, message.campaign_id)
    owner = db.get(User, campaign.owner_id) if campaign is not None else None
    if owner is None:
        return None
    return signature_data_for_owner(db, owner)


def _tracked_logo_url(message: OutreachMessage) -> str | None:
    """The signed logo address that records this email's opens (T-629), or None if tracking is off.

    Read from settings at send time, so switching OPEN_TRACKING_ENABLED affects every email built
    afterwards. Settings validation guarantees the base URL and secret exist when it is on.
    """
    settings = get_settings()
    if not settings.open_tracking_enabled:
        return None
    assert settings.open_tracking_base_url is not None  # checked at startup when enabled
    assert settings.open_tracking_secret is not None
    return open_tracking_logo_url(
        settings.open_tracking_base_url,
        message.id,
        settings.open_tracking_secret.get_secret_value(),
    )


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
        signature=_signature_data(db, message),
        open_tracking_logo_url=_tracked_logo_url(message),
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
