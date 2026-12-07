"""Outbox queries: the sending queue with its stored copies, scoped by role (M5-A6).

Needed so reps and admins can see every message of a campaign, why one waits, and exactly what
a sent email looked like (D-081, D-083). Business rules live here; outbox_api.py is a thin
wrapper. Scope (M5-A6 decision 7): a rep sees the messages of the campaigns they own; managers
and admins see all, read-only (Q-ROLES-03). Another rep's message is "not found", never
"forbidden", so its existence is not revealed. Reads only: nothing is audited.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import ColumnElement, Row, Select, func, select
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign, EmailDraft
from app.content.models import EmailStructureStep
from app.core.models import User, UserRole
from app.core.visibility import viewable_owner_ids
from app.leads.models import Person, PersonEmail
from app.mail.models import OutboxMessage
from app.mail.schemas import OutboxDetail, OutboxItem, OutboxListResponse
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.settings import read_test_recipients


class OutboxMessageNotFoundError(Exception):
    """No such queue row, or it belongs to another rep's campaign."""


class OutboxCopyNotFoundError(Exception):
    """The message exists but was not sent yet, so there is no email to open."""


@dataclass(frozen=True, slots=True)
class OutboxFilters:
    """Optional list filters. The dates are UTC calendar days of the row's "when": the send
    time, else the scheduled time, else the planned time.
    """

    campaign_id: uuid.UUID | None = None
    status: OutreachMessageStatus | None = None
    step: EmailStructureStep | None = None
    date_from: date | None = None
    date_to: date | None = None


def _when() -> ColumnElement[datetime]:
    """The moment a row is ordered and date-filtered by."""
    return func.coalesce(
        OutreachMessage.sent_at, OutreachMessage.scheduled_for, OutreachMessage.planned_for
    )


def _day_start(day: date) -> datetime:
    """Midnight UTC at the start of the day."""
    return datetime.combine(day, time.min, tzinfo=UTC)


def _base_query(actor: User) -> Select[Any]:
    """The joined query of a list row, already limited to what the actor may see."""
    query = (
        select(
            OutreachMessage,
            Campaign.name,
            EmailDraft.step,
            PersonEmail.address,
            Person.first_name,
            Person.last_name,
            OutboxMessage,
        )
        .join(Campaign, Campaign.id == OutreachMessage.campaign_id)
        .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
        .join(PersonEmail, PersonEmail.id == OutreachMessage.person_email_id)
        .join(Person, Person.id == OutreachMessage.person_id)
        .outerjoin(OutboxMessage, OutboxMessage.outreach_message_id == OutreachMessage.id)
    )
    if actor.role not in (UserRole.MANAGER, UserRole.ADMIN):
        query = query.where(Campaign.owner_id.in_(viewable_owner_ids(actor)))
    return query


def _to_item(row: Row[Any], test_recipients: frozenset[str]) -> OutboxItem:
    """Map one joined row to a list item."""
    message, campaign_name, step, address, first_name, last_name, copy = row
    return OutboxItem(
        message_id=message.id,
        campaign_id=message.campaign_id,
        campaign_name=campaign_name,
        step=step.value,
        status=message.status.value,
        recipient_address=address,
        recipient_name=" ".join(part for part in (first_name, last_name) if part),
        subject=copy.subject if copy is not None else None,
        planned_for=message.planned_for,
        scheduled_for=message.scheduled_for,
        sent_at=message.sent_at,
        defer_reason=message.defer_reason,
        attempts=message.attempts,
        next_retry_at=message.next_retry_at,
        has_copy=copy is not None,
        # Real sending is not available in M5; this only shows what the D-081 rule would do.
        would_be_blocked_in_real_mode=address.strip().lower() not in test_recipients,
    )


def list_outbox(
    db: Session, actor: User, filters: OutboxFilters, *, limit: int, offset: int
) -> OutboxListResponse:
    """One page of the Outbox, newest first, limited to what the actor may see."""
    query = _base_query(actor)
    if filters.campaign_id is not None:
        query = query.where(OutreachMessage.campaign_id == filters.campaign_id)
    if filters.status is not None:
        query = query.where(OutreachMessage.status == filters.status)
    if filters.step is not None:
        query = query.where(EmailDraft.step == filters.step)
    if filters.date_from is not None:
        query = query.where(_when() >= _day_start(filters.date_from))
    if filters.date_to is not None:
        query = query.where(_when() < _day_start(filters.date_to) + timedelta(days=1))

    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    rows = db.execute(
        query.order_by(_when().desc(), OutreachMessage.id.desc()).limit(limit).offset(offset)
    ).all()
    recipients = frozenset(read_test_recipients(db))
    return OutboxListResponse(
        items=[_to_item(row, recipients) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


def get_outbox_detail(db: Session, actor: User, message_id: uuid.UUID) -> OutboxDetail:
    """The sent email of one queue row, as the recipient would see it.

    Raises:
        OutboxMessageNotFoundError: No such row, or it is another rep's.
        OutboxCopyNotFoundError: The email was not sent yet.
    """
    row = db.execute(_base_query(actor).where(OutreachMessage.id == message_id)).one_or_none()
    if row is None:
        raise OutboxMessageNotFoundError
    copy: OutboxMessage | None = row[6]
    if copy is None:
        raise OutboxCopyNotFoundError
    item = _to_item(row, frozenset(read_test_recipients(db)))
    headers = copy.headers if isinstance(copy.headers, dict) else {}
    return OutboxDetail(
        **item.model_dump(),
        html_body=copy.body_html,
        text_body=copy.body_text,
        headers={str(key): str(value) for key, value in headers.items()},
        internet_message_id=copy.internet_message_id,
    )
