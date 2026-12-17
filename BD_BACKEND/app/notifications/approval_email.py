"""Emails to the admins, sent from the rep's own mailbox, when a rep submits an approval request.

Needed so an admin who is not looking at the bell still learns that a rep is waiting, and can
open the exact page that needs a decision. Used by the four request endpoints in
outreach/control_api.py (lead approval, whole-campaign approval, custom setting override, paused
campaign changes): they call `queue_approval_email()` after their own commit, and the Procrastinate
job `notifications.send_approval_email` (approval_email_tasks.py) calls `deliver_approval_emails()`.

Design rules:
- The request is already saved. A missing mailbox, a revoked token or a queue problem only
  produces a notice (`ApprovalEmailNotice`) and a log line; it never fails the request. The
  in-app alert (notifications/services.py) stays the fallback.
- The mail leaves from the rep's own approved mailbox (D-013) through the same Graph client the
  staff invites use; in MAIL_PROVIDER=mock mode nothing leaves the machine.
- Staff mail is not prospect outreach, so the D-081 test-recipient list does not apply (same
  decision as invites, M7-D10).
- `approval_email_deliveries` makes the job safe to retry: an admin already emailed about a
  request is skipped.
- Every user-supplied string is HTML-escaped; the link is built from FRONTEND_ORIGIN.
"""

import asyncio
import enum
import html
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, Protocol

from procrastinate.exceptions import AlreadyEnqueued
from sqlalchemy import case, select
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign, EmailSequence
from app.campaigns.pause_models import CampaignPauseSession, PauseSessionStatus
from app.config import get_settings
from app.core.clock import now
from app.core.models import User, UserRole
from app.mail.connection_contracts import (
    GraphAuthError,
    GraphPermanentError,
    graph_enabled,
    is_sendable,
)
from app.mail.graph_tokens import client_for_mailbox
from app.notifications.models import ApprovalEmailDelivery
from app.outreach import pause_governance
from app.outreach.models import Mailbox, MailboxConnectionStatus
from app.worker import app

logger = logging.getLogger(__name__)

SEND_APPROVAL_EMAIL_TASK_NAME: Final = "notifications.send_approval_email"

# Reasons returned to the API caller (and logged); fixed words, never free text.
REASON_MAILBOX_NOT_CONNECTED: Final = "mailbox_not_connected"
REASON_NO_ADMIN_RECIPIENT: Final = "no_admin_recipient"
REASON_QUEUE_UNAVAILABLE: Final = "queue_unavailable"

# Keeps the subject one line and under the 255-character column of the stored record.
_MAX_SUBJECT_PART: Final = 80


class StaffMailClient(Protocol):
    """The one GraphClient method used here (keeps notifications off mail.graph_client)."""

    def send_mail(self, *, subject: str, html_body: str, to_address: str) -> None:
        """Send one HTML email from the mailbox the client acts as."""
        ...


ClientFactory = Callable[[uuid.UUID], StaffMailClient]


class ApprovalKind(enum.StrEnum):
    """The rep-to-admin requests that send an email, with the label used in the subject."""

    LEAD_APPROVAL = "lead_approval"
    CAMPAIGN_APPROVAL = "campaign_approval"
    SETTING_OVERRIDE = "setting_override"
    PAUSE_CHANGES = "pause_changes"


_ENTITY_TYPE: Final = {
    ApprovalKind.LEAD_APPROVAL: "Lead approval",
    ApprovalKind.CAMPAIGN_APPROVAL: "Campaign approval",
    ApprovalKind.SETTING_OVERRIDE: "Campaign settings",
    ApprovalKind.PAUSE_CHANGES: "Campaign changes",
}


@dataclass(frozen=True)
class ApprovalEmailNotice:
    """What the API tells the rep about the email: queued, or why it will not be sent.

    `email_notification_sent` is True when the job was queued, because the send itself happens
    later in the worker; it is False with a `reason` when no email will be sent.
    """

    email_notification_sent: bool
    reason: str | None = None


@dataclass(frozen=True)
class ApprovalEmailContent:
    """One finished email: subject, HTML body and the plain-text fallback."""

    subject: str
    html_body: str
    text_body: str


def find_sender_mailbox(db: Session, campaign: Campaign, rep: User) -> Mailbox | None:
    """The rep's own mailbox the email can leave from, or None.

    Prefers the owner's primary mailbox (T-578), then the campaign's mailbox, then any other
    active mailbox the rep owns; a primary that cannot send is skipped. In graph mode
    only an `approved` mailbox qualifies (the Mailbox Approval Gate); in mock mode any active
    one does, as for every other M5/M6 behaviour.
    """
    rows = db.scalars(
        select(Mailbox)
        .where(Mailbox.owner_id == rep.id, Mailbox.is_active.is_(True))
        .order_by(
            # The owner's chosen primary mailbox wins (T-578), then the campaign's mailbox.
            case(
                (Mailbox.is_primary.is_(True), 0), (Mailbox.id == campaign.mailbox_id, 1), else_=2
            ),
            Mailbox.created_at,
        )
    ).all()
    for mailbox in rows:
        if not graph_enabled() or is_sendable(mailbox.connection_status):
            return mailbox
    return None


def admin_recipients(db: Session, rep: User) -> list[User]:
    """Every active admin except the requester (an admin submitting changes needs no email)."""
    return list(
        db.scalars(
            select(User)
            .where(User.role == UserRole.ADMIN, User.is_active.is_(True), User.id != rep.id)
            .order_by(User.email)
        )
    )


def recipient_address(db: Session, admin: User) -> str:
    """Where this admin reads mail: their primary connected mailbox, else any connected one.

    The login email of an account (for example a seeded admin@...) is often not a real inbox,
    while the mailbox the admin connected to Microsoft is, so that address comes first (T-579).
    Falls back to the login email when the admin has no connected mailbox (and in mock mode).
    """
    connected = db.scalars(
        select(Mailbox)
        .where(
            Mailbox.owner_id == admin.id,
            Mailbox.is_active.is_(True),
            Mailbox.connection_status.in_(
                (MailboxConnectionStatus.APPROVED, MailboxConnectionStatus.PENDING_APPROVAL)
            ),
        )
        .order_by(Mailbox.is_primary.desc(), Mailbox.created_at)
    ).first()
    return connected.address if connected is not None else admin.email


def review_link(kind: ApprovalKind, campaign_id: uuid.UUID) -> str:
    """The absolute page where the admin decides, from FRONTEND_ORIGIN (never a fixed host)."""
    origin = get_settings().frontend_origin.rstrip("/")
    suffix = "/monitor" if kind is ApprovalKind.PAUSE_CHANGES else ""
    return f"{origin}/campaigns/{campaign_id}{suffix}"


def _one_line(value: str, limit: int = _MAX_SUBJECT_PART) -> str:
    """Collapse whitespace (including CR/LF, so a name cannot inject a header) and shorten."""
    text = " ".join(value.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _summary_lines(
    db: Session, kind: ApprovalKind, campaign: Campaign, detail_id: uuid.UUID | None
) -> list[str]:
    """Plain-text lines saying what is asked, including the rep's note or the key changes."""
    if kind is ApprovalKind.LEAD_APPROVAL:
        lines = ["Asked you to approve the emails of one lead."]
        sequence = db.get(EmailSequence, detail_id) if detail_id else None
        if sequence is not None and sequence.approval_request_note:
            lines.append(f"Note from the rep: {sequence.approval_request_note}")
        return lines
    if kind is ApprovalKind.CAMPAIGN_APPROVAL:
        return ["Asked you to approve the emails of every lead that is ready."]
    if kind is ApprovalKind.SETTING_OVERRIDE:
        keys = sorted((campaign.custom_settings_json or {}).keys())
        lines = ["Asked you to approve custom sending settings for this campaign."]
        if keys:
            lines.append("Settings: " + ", ".join(keys))
        if campaign.setting_override_reason:
            lines.append(f"Reason: {campaign.setting_override_reason}")
        return lines
    session = db.scalars(
        select(CampaignPauseSession)
        .where(
            CampaignPauseSession.campaign_id == campaign.id,
            CampaignPauseSession.status == PauseSessionStatus.SUBMITTED,
        )
        .order_by(CampaignPauseSession.submitted_at.desc())
    ).first()
    lines = ["Sent you the changes made while the campaign was paused."]
    if session is not None:
        lines.append(
            f"Items waiting for a decision: {pause_governance.count_undecided(db, session)}"
        )
        if session.overall_change_note:
            lines.append(f"Note from the rep: {session.overall_change_note}")
    return lines


def build_approval_email(
    db: Session,
    kind: ApprovalKind,
    campaign: Campaign,
    rep: User,
    detail_id: uuid.UUID | None = None,
) -> ApprovalEmailContent:
    """Render the subject, escaped HTML body and plain-text body of one approval email."""
    rep_name = rep.name or rep.email
    entity_type = _ENTITY_TYPE[kind]
    subject = (
        f"[Approval Required] {entity_type}: {_one_line(campaign.name)} — "
        f"requested by {_one_line(rep_name)}"
    )
    link = review_link(kind, campaign.id)
    lines = _summary_lines(db, kind, campaign, detail_id)
    escaped_lines = "".join(f"<p>{html.escape(line)}</p>" for line in lines)
    html_body = (
        '<div style="font-family:Arial,sans-serif;font-size:14px;color:#1a1a1a">'
        f"<p><strong>{html.escape(rep_name)}</strong> ({html.escape(rep.email)}) "
        f"is waiting for your decision on {html.escape(entity_type.lower())} "
        f"for <strong>{html.escape(campaign.name)}</strong>.</p>"
        f"{escaped_lines}"
        f'<p><a href="{html.escape(link, quote=True)}" style="display:inline-block;'
        "padding:10px 18px;background:#1d4ed8;color:#ffffff;text-decoration:none;"
        'border-radius:6px">Review &amp; Approve Request</a></p>'
        f'<p style="color:#555555">If the button does not work, open this link:<br>'
        f"{html.escape(link)}</p></div>"
    )
    text_body = "\n".join(
        [
            f"{rep_name} ({rep.email}) is waiting for your decision on "
            f"{entity_type.lower()} for {campaign.name}.",
            "",
            *lines,
            "",
            "Review & Approve Request:",
            link,
        ]
    )
    return ApprovalEmailContent(subject=subject, html_body=html_body, text_body=text_body)


def queue_approval_email(
    db: Session,
    kind: ApprovalKind,
    campaign: Campaign,
    rep: User,
    detail_id: uuid.UUID | None = None,
) -> ApprovalEmailNotice:
    """Queue the email job for a request that is already committed. Never raises.

    The cheap checks run here so the rep learns at once why no email will go out; the actual
    send is the worker's job and cannot slow down or fail the HTTP response.

    Args:
        db: Session used for the lookups only; the caller has committed the request.
        kind: Which request this is.
        campaign: The campaign the request is about.
        rep: The user who submitted the request.
        detail_id: The sequence id for a single-lead request (its note goes in the email).
    """
    request_key = f"{kind.value}:{campaign.id}:{now().isoformat()}"
    if find_sender_mailbox(db, campaign, rep) is None:
        # approval_request_id is the request key: requests have no table of their own.
        logger.warning(
            "approval email not queued: reason=%s approval_request_id=%s rep_id=%s",
            REASON_MAILBOX_NOT_CONNECTED,
            request_key,
            rep.id,
        )
        return ApprovalEmailNotice(False, REASON_MAILBOX_NOT_CONNECTED)
    if not admin_recipients(db, rep):
        logger.warning(
            "approval email not queued: reason=%s approval_request_id=%s rep_id=%s",
            REASON_NO_ADMIN_RECIPIENT,
            request_key,
            rep.id,
        )
        return ApprovalEmailNotice(False, REASON_NO_ADMIN_RECIPIENT)

    async def _defer() -> None:
        async with app.open_async():
            try:
                await app.configure_task(
                    name=SEND_APPROVAL_EMAIL_TASK_NAME, queueing_lock=request_key
                ).defer_async(
                    kind=kind.value,
                    campaign_id=str(campaign.id),
                    rep_id=str(rep.id),
                    request_key=request_key,
                    detail_id=str(detail_id) if detail_id else None,
                )
            except AlreadyEnqueued:
                pass  # the same request is already waiting; one email is enough

    try:
        asyncio.run(_defer())
    except Exception:  # noqa: BLE001 - best effort after the commit, see docstring
        logger.warning(
            "approval email not queued: reason=%s approval_request_id=%s rep_id=%s",
            REASON_QUEUE_UNAVAILABLE,
            request_key,
            rep.id,
        )
        return ApprovalEmailNotice(False, REASON_QUEUE_UNAVAILABLE)
    return ApprovalEmailNotice(True)


def deliver_approval_emails(
    db: Session,
    kind: ApprovalKind,
    campaign_id: uuid.UUID,
    rep_id: uuid.UUID,
    request_key: str,
    detail_id: uuid.UUID | None = None,
    client_factory: ClientFactory | None = None,
) -> int:
    """Email every admin about one request from the rep's mailbox; commits after each admin.

    An admin already recorded in `approval_email_deliveries` for this `request_key` is skipped,
    so a retry only sends what is still missing. A token that needs reconnecting or a refusal
    from Microsoft stops the run with a log line (retrying cannot help); a throttled or
    temporary Graph error propagates so the job's retry strategy tries again later.

    Args:
        client_factory: Builds the GraphClient acting as a mailbox; defaults to
            `client_for_mailbox`, looked up at call time (tests replace it).

    Returns:
        How many emails were sent (or, in mock mode, accepted) in this run.

    Raises:
        GraphTransientError, GraphThrottledError: The send failed for a temporary reason.
    """
    campaign = db.get(Campaign, campaign_id)
    rep = db.get(User, rep_id)
    if campaign is None or rep is None:
        logger.warning("approval email skipped: request or rep no longer exists %s", request_key)
        return 0
    mailbox = find_sender_mailbox(db, campaign, rep)
    if mailbox is None:
        logger.warning(
            "approval email not sent: reason=%s approval_request_id=%s rep_id=%s",
            REASON_MAILBOX_NOT_CONNECTED,
            request_key,
            rep_id,
        )
        return 0
    content = build_approval_email(db, kind, campaign, rep, detail_id)
    factory = client_factory or client_for_mailbox
    sent = 0
    for admin in admin_recipients(db, rep):
        already = db.scalar(
            select(ApprovalEmailDelivery.id).where(
                ApprovalEmailDelivery.request_key == request_key,
                ApprovalEmailDelivery.admin_id == admin.id,
            )
        )
        if already is not None:
            continue
        if graph_enabled():
            try:
                factory(mailbox.id).send_mail(
                    subject=content.subject,
                    html_body=content.html_body,
                    to_address=recipient_address(db, admin),
                )
            except (GraphAuthError, GraphPermanentError) as error:
                # The token is revoked/expired or Microsoft refused: a retry cannot fix it.
                logger.warning(
                    "approval email not sent: reason=%s approval_request_id=%s rep_id=%s",
                    getattr(error, "reason", type(error).__name__),
                    request_key,
                    rep_id,
                )
                return sent
        # Mock mode: nothing leaves the machine, but the record is kept so tests and retries
        # behave exactly like graph mode.
        db.add(
            ApprovalEmailDelivery(request_key=request_key, admin_id=admin.id, mailbox_id=mailbox.id)
        )
        db.commit()
        sent += 1
    return sent
