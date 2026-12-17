"""Choose the sender and assemble the email of one queue row (M5-A6).

Needed so the send pipeline (M5-A7) has one call, `deliver_message`, that turns an approved
draft into a finished email and hands it to the right sender, without knowing which sender it is.
In M5 `get_sender` always returns the MockSender; Graph is added here in M7 and real sending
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
from app.content.company_profile import read_company_profile
from app.content.company_rules import signature_title_line
from app.content.models import EmailStructureStep
from app.core.models import User
from app.leads.models import PersonEmail
from app.mail.contracts import EmailAttachment, RenderedEmail, Sender, SendResult
from app.mail.mock import MockSender
from app.mail.models import OutboxMessage
from app.mail.rendering import build_email, message_id_for, reply_subject
from app.mail.signature import SignatureData
from app.mail.threads import (
    ThreadNotFoundError,
    conversation_id_of,
    earlier_message_ids,
    get_or_create_thread,
    require_thread,
)
from app.outreach.models import Mailbox, OutreachMessage


class EmailNotReadyError(Exception):
    """The email cannot be built yet: the draft has no text or subject, or a follow-up's first
    email was not sent (no thread). Not a technical failure: the caller decides what to do.
    """


def get_sender(db: Session, message: OutreachMessage) -> Sender:
    """The sender for this queue row: always the MockSender in M5 (nothing leaves the machine)."""
    return MockSender(db, message)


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
