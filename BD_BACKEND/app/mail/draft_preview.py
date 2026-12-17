"""The email of one draft as the recipient will see it, without sending anything (T-527).

Needed so a rep or reviewer can check the logo, the styled signature and the footer on the review
page before anything is queued. It builds the HTML and text with the same pure functions the send
pipeline uses (`render_html`, `render_text`, `signature_data_for_owner`, `reply_subject`), so the
preview cannot show something different from what is sent. Strictly read-only: it never commits,
creates a thread or outbox row, writes an audit event or changes a draft or status, and it shows
the SAVED draft only (an unsaved edit must be saved first). Who may look is decided by
`review.get_sequence`: the owner, or read-only for a manager or admin; anyone else gets "not found".
"""

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.campaigns import review
from app.campaigns.models import Campaign
from app.core.models import User
from app.mail.rendering import render_html, render_text, reply_subject, unsubscribe_mailto
from app.mail.senders import signature_data_for_owner
from app.outreach.models import Mailbox

FIRST_STEP = 1


class PreviewEmailNotFoundError(Exception):
    """The sequence has no email for this step."""


class PreviewNotReadyError(Exception):
    """The draft has no text (or the first email has no subject), so there is nothing to show."""


@dataclass(frozen=True, slots=True)
class DraftPreview:
    """The rendered email: the final subject and both bodies, as sending would build them."""

    subject: str
    html_body: str
    text_body: str


def preview_email(db: Session, viewer: User, sequence_id: uuid.UUID, step: int) -> DraftPreview:
    """Render one email of a sequence the way the recipient will receive it.

    Args:
        db: Open session; only read from, never committed.
        viewer: The signed-in user; the permission and 404 rules are those of the review page.
        sequence_id: The sequence to preview.
        step: 1 for the first email, 2 and 3 for the follow-ups.

    Raises:
        review.SequenceNotFoundError: No such sequence, or it is another rep's.
        PreviewEmailNotFoundError: The sequence has no email for this step.
        PreviewNotReadyError: The draft has no text, or the first email has no subject.
    """
    detail = review.get_sequence(db, viewer, sequence_id)
    emails = {email.step: email for email in detail.emails}
    email = emails.get(step)
    if email is None:
        raise PreviewEmailNotFoundError
    first = emails.get(FIRST_STEP)
    first_subject = (first.subject or "").strip() if first is not None else ""
    if not email.body.strip() or not first_subject:
        raise PreviewNotReadyError

    campaign = db.get(Campaign, detail.summary.campaign_id)
    owner = db.get(User, detail.summary.owner_id)
    # Both rows are enforced parents of the sequence (review._load checked them already).
    assert campaign is not None
    assert owner is not None
    # The unsubscribe button points at the campaign's mailbox, else the owner's own address; it is
    # inert inside the sandboxed preview, so this only keeps the link realistic.
    mailbox = db.get(Mailbox, campaign.mailbox_id) if campaign.mailbox_id else None
    mailto = unsubscribe_mailto(
        mailbox.address if mailbox is not None else owner.email,
        detail.summary.lead_email or "",
    )
    signature = signature_data_for_owner(db, owner)
    return DraftPreview(
        subject=first_subject if step == FIRST_STEP else reply_subject(first_subject),
        html_body=render_html(email.body, mailto, signature),
        text_body=render_text(email.body, mailto, signature),
    )
