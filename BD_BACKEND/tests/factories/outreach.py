"""Test factories for the outreach tables: mailboxes, the send queue and send attempts.

Needed so tests build a valid queued email (with its draft, lead, address and mailbox) in one
line (M1 task B11). A queue row is built from the chain of its draft, so its campaign, person
and recipient address always belong together. All data is synthetic; times come only from
core.clock.now().
"""

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.campaigns.models import (
    Campaign,
    CampaignLead,
    CampaignStatus,
    EmailDraft,
    EmailSequence,
    SequenceStatus,
)
from app.core.clock import now, real_now, set_offset
from app.core.models import User
from app.leads.models import Person
from app.outreach.campaign_control import start_campaign
from app.outreach.models import Mailbox, OutreachMessage, OutreachMessageStatus, SendAttempt
from app.outreach.planning import FIRST_EMAIL_DELAY
from app.outreach.throttle import SEND_INTERVAL
from factories.campaigns import (
    make_campaign,
    make_campaign_lead,
    make_email_draft,
    make_email_sequence,
    make_reviewable_sequence,
)
from factories.common import next_number, persist
from factories.core import make_user
from factories.leads import make_person_email

# How far ahead a default message is planned; only has to be in the future.
DEFAULT_PLAN_OFFSET = timedelta(days=1)


def make_mailbox(session: Session, *, owner: User | None = None, **overrides: object) -> Mailbox:
    """Insert an active mailbox with a unique lowercase address (shared unless an owner is set)."""
    fields: dict[str, object] = {
        "address": f"mailbox{next_number()}@example.com",
        "owner_id": owner.id if owner else None,
    }
    return persist(session, Mailbox(**{**fields, **overrides}))


def make_outreach_message(
    session: Session,
    *,
    draft: EmailDraft | None = None,
    mailbox: Mailbox | None = None,
    **overrides: object,
) -> OutreachMessage:
    """Insert a planned queue row for the draft (a new draft chain and mailbox if none are given).

    The campaign and person come from the draft's own sequence and lead, and a new work
    address is created for that person, so the row is consistent.
    """
    draft = draft or make_email_draft(session)
    sequence = session.get(EmailSequence, draft.sequence_id)
    lead = session.get(CampaignLead, sequence.campaign_lead_id)
    person = session.get(Person, lead.person_id)
    fields: dict[str, object] = {
        "draft_id": draft.id,
        "campaign_id": lead.campaign_id,
        "person_id": person.id,
        "person_email_id": make_person_email(session, person=person).id,
        "mailbox_id": (mailbox or make_mailbox(session)).id,
        "planned_for": now() + DEFAULT_PLAN_OFFSET,
        "idempotency_key": f"idempotency-key-{next_number()}",
    }
    return persist(session, OutreachMessage(**{**fields, **overrides}))


def make_startable_campaign(
    session: Session,
    *,
    owner: User | None = None,
    leads: int = 1,
    with_mailbox: bool = True,
) -> Campaign:
    """Insert an approved campaign ready for "Start sending" (M5-A4 tests).

    Each lead has an approved three-email sequence and one primary work address. The owner gets
    one active mailbox unless `with_mailbox` is False.
    """
    owner = owner or make_user(session)
    campaign = make_campaign(session, owner=owner, status=CampaignStatus.APPROVED)
    if with_mailbox:
        make_mailbox(session, owner=owner)
    for _ in range(leads):
        sequence = make_reviewable_sequence(
            session, campaign=campaign, status=SequenceStatus.APPROVED
        )
        lead = session.get(CampaignLead, sequence.campaign_lead_id)
        make_person_email(session, person=session.get(Person, lead.person_id), is_primary=True)
    return campaign


def freeze_clock_at(moment: datetime) -> None:
    """Make core.clock.now() read `moment` (to within the test's run time) in this process.

    Needed because the sending window and the daily and hourly caps depend on the time of day,
    which a test must not leave to the real clock. Tests undo it with core.clock.reset_offset().
    """
    set_offset(moment - real_now())


def start_campaign_at(session: Session, campaign: Campaign, moment: datetime) -> None:
    """Start the campaign so its first email is already due at `moment`, and leave the clock there.

    Needed because Start plans the first email one FIRST_EMAIL_DELAY later and staggers the
    leads one SEND_INTERVAL apart, so a test that starts a campaign and then ticks at the same
    instant would find nothing (or only the first lead) due. The campaign is started early
    enough for the last lead's slot to be due (plus one second for the few milliseconds the test
    takes), then the clock moves to `moment`, where the test continues.
    """
    owner = session.get(User, campaign.owner_id)
    lead_count = session.scalar(
        select(func.count())
        .select_from(CampaignLead)
        .where(CampaignLead.campaign_id == campaign.id)
    )
    head_start = FIRST_EMAIL_DELAY + SEND_INTERVAL * max(lead_count - 1, 0) + timedelta(seconds=1)
    freeze_clock_at(moment - head_start)
    start_campaign(session, owner, campaign.id)
    freeze_clock_at(moment)


def make_counted_message(
    session: Session,
    *,
    mailbox: Mailbox,
    when: datetime,
    person: Person | None = None,
    status: OutreachMessageStatus = OutreachMessageStatus.SENT,
    **overrides: object,
) -> OutreachMessage:
    """Insert a message that counts toward the caps: sent (or scheduled) at `when`.

    It gets its own campaign, lead and first-email draft for `person` (a new person if none is
    given), so one person can have several counted messages without sharing a draft.
    """
    lead = make_campaign_lead(session, campaign=make_campaign(session), person=person)
    draft = make_email_draft(session, sequence=make_email_sequence(session, campaign_lead=lead))
    fields: dict[str, object] = {
        "status": status,
        "planned_for": when,
        "scheduled_for": when,
        "sent_at": when if status is OutreachMessageStatus.SENT else None,
    }
    return make_outreach_message(session, draft=draft, mailbox=mailbox, **{**fields, **overrides})


def make_send_attempt(
    session: Session, *, message: OutreachMessage | None = None, **overrides: object
) -> SendAttempt:
    """Insert attempt number 1 of the message (a new message if none is given), no error."""
    fields: dict[str, object] = {
        "message_id": (message or make_outreach_message(session)).id,
        "attempt_number": 1,
    }
    return persist(session, SendAttempt(**{**fields, **overrides}))
