"""Per-lead sending status of a started campaign (M5-A8).

Needed so the campaign operation panel and the results CSV can answer "what happened to each
lead's three emails" without the browser grouping queue rows (no business rules in the
frontend). Lives in outreach because `campaigns` may not import it. Read-only: the owning rep
sees own campaigns, managers and admins see all (Q-ROLES-03); another rep's campaign is "not
found", never "forbidden". The step cell shows the send time if sent, else the scheduled time,
else the planned time, plus the defer reason.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign, EmailDraft
from app.campaigns.services import CampaignNotFoundError, can_view_campaign
from app.content.models import EmailStructureStep
from app.core.models import User
from app.core.permissions import Permission, PermissionDeniedError, has_permission
from app.leads.models import Company, Person, PersonEmail
from app.outreach.models import OutreachMessage
from app.outreach.schemas import LeadSendingRow, SendingStatusResponse, StepCell


@dataclass(frozen=True, slots=True)
class LeadPage:
    """The people of a page (in display order) with the total number of people."""

    people: list[uuid.UUID]
    total: int


def load_visible_campaign(
    db: Session, actor: User, campaign_id: uuid.UUID, permission: Permission
) -> Campaign:
    """Return the campaign if the actor holds the capability and may see it.

    Raises:
        PermissionDeniedError: the actor's role does not grant the capability.
        CampaignNotFoundError: no such campaign, or it is another rep's.
    """
    if not has_permission(actor, permission):
        raise PermissionDeniedError
    campaign = db.get(Campaign, campaign_id)
    if campaign is None or not can_view_campaign(actor, campaign):
        raise CampaignNotFoundError
    return campaign


def _people_with_messages(
    db: Session, campaign_id: uuid.UUID, *, limit: int | None, offset: int
) -> LeadPage:
    """People who have queue rows in the campaign, ordered by name, one page of them."""
    queued = (
        select(OutreachMessage.person_id)
        .where(OutreachMessage.campaign_id == campaign_id)
        .group_by(OutreachMessage.person_id)
        .subquery()
    )
    total = db.scalar(select(func.count()).select_from(queued)) or 0
    query = (
        select(Person.id)
        .join(queued, queued.c.person_id == Person.id)
        .order_by(Person.last_name, Person.first_name, Person.id)
        .offset(offset)
    )
    if limit is not None:
        query = query.limit(limit)
    return LeadPage(people=list(db.scalars(query)), total=total)


def _cell(message: OutreachMessage) -> StepCell:
    """The step cell of one queue row."""
    return StepCell(
        status=message.status.value,
        when=message.sent_at or message.scheduled_for or message.planned_for,
        defer_reason=message.defer_reason,
    )


def build_rows(
    db: Session, campaign_id: uuid.UUID, people: Sequence[uuid.UUID]
) -> list[LeadSendingRow]:
    """One row per person, in the order given, with the three step cells."""
    if not people:
        return []
    messages = db.execute(
        select(OutreachMessage, EmailDraft.step, PersonEmail.address)
        .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
        .join(PersonEmail, PersonEmail.id == OutreachMessage.person_email_id)
        .where(OutreachMessage.campaign_id == campaign_id, OutreachMessage.person_id.in_(people))
    ).all()
    cells: dict[uuid.UUID, dict[EmailStructureStep, StepCell]] = {}
    addresses: dict[uuid.UUID, str] = {}
    for message, step, address in messages:
        cells.setdefault(message.person_id, {})[step] = _cell(message)
        addresses.setdefault(message.person_id, address)
    details = {
        person.id: (person, company_name)
        for person, company_name in db.execute(
            select(Person, Company.name)
            .outerjoin(Company, Company.id == Person.company_id)
            .where(Person.id.in_(people))
        )
    }
    rows: list[LeadSendingRow] = []
    for person_id in people:
        person, company_name = details[person_id]
        by_step = cells.get(person_id, {})
        rows.append(
            LeadSendingRow(
                person_id=person_id,
                name=" ".join(part for part in (person.first_name, person.last_name) if part),
                title=person.title,
                company_name=company_name,
                recipient_address=addresses[person_id],
                first_email=by_step.get(EmailStructureStep.FIRST_EMAIL),
                follow_up_1=by_step.get(EmailStructureStep.FOLLOW_UP_1),
                follow_up_2=by_step.get(EmailStructureStep.FOLLOW_UP_2),
            )
        )
    return rows


def load_all_rows(db: Session, campaign_id: uuid.UUID) -> list[LeadSendingRow]:
    """Every lead of the campaign that has queue rows (used by the results CSV)."""
    page = _people_with_messages(db, campaign_id, limit=None, offset=0)
    return build_rows(db, campaign_id, page.people)


def count_leads(db: Session, campaign_id: uuid.UUID) -> int:
    """How many leads of the campaign have queue rows."""
    return _people_with_messages(db, campaign_id, limit=1, offset=0).total


def get_sending_status(
    db: Session, actor: User, campaign_id: uuid.UUID, *, limit: int, offset: int
) -> SendingStatusResponse:
    """One page of per-lead sending status and the campaign's totals by queue status.

    Raises:
        PermissionDeniedError: the actor may not view the outbox.
        CampaignNotFoundError: no such campaign, or it is another rep's.
    """
    campaign = load_visible_campaign(db, actor, campaign_id, Permission.VIEW_OUTBOX)
    page = _people_with_messages(db, campaign.id, limit=limit, offset=offset)
    totals = {
        status.value: count
        for status, count in db.execute(
            select(OutreachMessage.status, func.count())
            .where(OutreachMessage.campaign_id == campaign.id)
            .group_by(OutreachMessage.status)
        )
    }
    return SendingStatusResponse(
        totals=totals,
        items=build_rows(db, campaign.id, page.people),
        total=page.total,
        limit=limit,
        offset=offset,
    )
