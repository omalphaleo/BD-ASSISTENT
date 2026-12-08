"""Planning: turn an approved campaign into queued messages, three per lead (M5-A4).

Needed because approval ends M4 with nothing queued, and the scheduler (A5) and the send pipeline
(A7) only act on `outreach_messages` rows. `plan_messages` creates one `planned` row per draft of
every approved sequence, for the campaign's mailbox and the person's exact work address. It is
idempotent (a draft that already has a row is left alone) and it never sends or schedules.

Rules (M5-A4 plan, decisions 4 to 6):
- Step 1 is planned 25 to 30 seconds after the start time (the warm-up). Steps 2 and 3 get a
  provisional `planned_for` counted from
  the start date (+3 and +7 calendar days, rolling weekends forward to Monday, D-082) because
  step 1's real send time is unknown; A5 and A7 replace it from step 1's actual send, and A5
  considers steps 2 and 3 only after step 1 sent.
- The address is the primary usable work address, else the only usable work address. Several
  candidates without one clear choice are never guessed: the lead is skipped and counted.
- A lead that is ineligible at start (opt-out, reply, bounce, flags, contact limit, cooling-off,
  possible duplicate) is skipped and counted, never planned. The skip is not stored.
- Mailbox: the campaign's own, else the owner's single active mailbox (D-002, D-013).
"""

import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign, CampaignLead, EmailDraft, EmailSequence, SequenceStatus
from app.compliance.contracts import EligibilityReason
from app.compliance.eligibility import build_context, check_eligibility
from app.content.models import EmailStructureStep
from app.core.clock import now
from app.leads.models import EmailType, Person, PersonEmail
from app.outreach.calendar import follow_up_due, load_zone, parse_window_time, resolve_zone
from app.outreach.models import Mailbox, OutreachMessage, OutreachMessageStatus
from app.outreach.settings import read_default_timezone, read_sending_limits
from app.outreach.throttle import SEND_GAP_MAX_SECONDS, pick_gap

# Reasons a lead is skipped at start (machine-readable, shown by the start result and A8).
# The first email waits 25 to 30 seconds after Start (the warm-up, at most this long) so a rep can
# still pause or spot a mistake right away (same bounds as the send gap, throttle.py); it is
# still held by the normal sending window if that time falls outside it.
FIRST_EMAIL_DELAY: Final = timedelta(seconds=SEND_GAP_MAX_SECONDS)
SKIP_INELIGIBLE: Final = "ineligible"
SKIP_NO_USABLE_EMAIL: Final = "no_usable_email"
SKIP_INCOMPLETE_SEQUENCE: Final = "incomplete_sequence"

# Email step -> the follow-up number the calendar uses (step 1 is planned for the start time).
FOLLOW_UP_STEP_NUMBER: Final[dict[EmailStructureStep, int]] = {
    EmailStructureStep.FOLLOW_UP_1: 2,
    EmailStructureStep.FOLLOW_UP_2: 3,
}
SEQUENCE_STEPS: Final = (
    EmailStructureStep.FIRST_EMAIL,
    EmailStructureStep.FOLLOW_UP_1,
    EmailStructureStep.FOLLOW_UP_2,
)


class NoMailboxError(Exception):
    """The campaign has no usable mailbox: none set, none owned by the rep, or it is inactive."""


class AmbiguousMailboxError(Exception):
    """The rep owns more than one active mailbox and the campaign names none."""


@dataclass(frozen=True, slots=True)
class PlanResult:
    """What one planning run did.

    Attributes:
        planned_leads: Leads that have all three messages after the run (new or already there).
        created_messages: Rows inserted by this run (zero on a repeat run).
        skipped: Skipped leads per reason (SKIP_* codes).
    """

    planned_leads: int
    created_messages: int
    skipped: dict[str, int]


def resolve_campaign_mailbox(db: Session, campaign: Campaign) -> Mailbox:
    """The mailbox the campaign sends from (D-002, D-013).

    The campaign's own mailbox if set, otherwise the owner's single active mailbox.

    Raises:
        NoMailboxError: Nothing usable: the named mailbox is inactive or missing, or the owner
            has no active mailbox.
        AmbiguousMailboxError: The owner has several active mailboxes and none is named.
    """
    if campaign.mailbox_id is not None:
        named = db.get(Mailbox, campaign.mailbox_id)
        if named is None or not named.is_active:
            raise NoMailboxError
        return named
    owned = list(
        db.scalars(
            select(Mailbox)
            .where(Mailbox.owner_id == campaign.owner_id, Mailbox.is_active.is_(True))
            .order_by(Mailbox.created_at, Mailbox.id)
        )
    )
    if not owned:
        raise NoMailboxError
    if len(owned) > 1:
        raise AmbiguousMailboxError
    return owned[0]


def pick_address(emails: Sequence[PersonEmail]) -> PersonEmail | None:
    """The one work address to email, or None when there is no clear choice (decision 6).

    Usable means a work address not marked invalid (D-072, D-073). One usable primary address
    wins; with no primary, a single usable address wins; anything else is ambiguous.
    """
    usable = [e for e in emails if e.type == EmailType.WORK and not e.is_invalid]
    primary = [e for e in usable if e.is_primary]
    if len(primary) == 1:
        return primary[0]
    if not primary and len(usable) == 1:
        return usable[0]
    return None


def idempotency_key(draft_id: uuid.UUID) -> str:
    """The queue key of a draft's message: one message per draft, so a repeat run adds nothing."""
    return f"draft:{draft_id}"


def _provisional_planned_for(
    step: EmailStructureStep, start: datetime, zone: ZoneInfo, window_start_text: str
) -> datetime:
    """Step 1 is planned 25 to 30 seconds after the start; follow-ups at +3 and +7 calendar days
    (weekend -> Mon)."""
    if step is EmailStructureStep.FIRST_EMAIL:
        return start + pick_gap()
    return follow_up_due(
        start, FOLLOW_UP_STEP_NUMBER[step], zone, parse_window_time(window_start_text)
    )


def _approved_leads(db: Session, campaign_id: uuid.UUID) -> list[tuple[EmailSequence, uuid.UUID]]:
    """Approved sequences of the campaign with their person ids, in a stable order."""
    rows = db.execute(
        select(EmailSequence, CampaignLead.person_id)
        .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
        .where(
            CampaignLead.campaign_id == campaign_id,
            EmailSequence.status == SequenceStatus.APPROVED,
        )
        .order_by(CampaignLead.created_at, CampaignLead.id)
    )
    return [(sequence, person_id) for sequence, person_id in rows]


def plan_messages(db: Session, campaign: Campaign, mailbox: Mailbox) -> PlanResult:
    """Create the missing `planned` messages of every approved sequence of the campaign.

    The caller owns the transaction (it locks the campaign first and commits after); this only
    adds rows and flushes. Running it twice creates nothing the second time.

    Args:
        db: Open session.
        campaign: The campaign being started.
        mailbox: The resolved sending mailbox (see resolve_campaign_mailbox).

    Returns:
        How many leads are planned, how many rows were created and which leads were skipped.
    """
    start = now()
    limits = read_sending_limits(db)
    default_zone = load_zone(read_default_timezone(db))
    context = build_context(db)

    leads = _approved_leads(db, campaign.id)
    sequence_ids = [sequence.id for sequence, _ in leads]
    drafts_by_sequence: dict[uuid.UUID, dict[EmailStructureStep, EmailDraft]] = {}
    for draft in db.scalars(select(EmailDraft).where(EmailDraft.sequence_id.in_(sequence_ids))):
        drafts_by_sequence.setdefault(draft.sequence_id, {})[draft.step] = draft
    existing_draft_ids = set(
        db.scalars(
            select(OutreachMessage.draft_id).where(OutreachMessage.campaign_id == campaign.id)
        )
    )
    people = {
        person.id: person
        for person in db.scalars(select(Person).where(Person.id.in_([pid for _, pid in leads])))
    }
    emails_by_person: dict[uuid.UUID, list[PersonEmail]] = {}
    for email in db.scalars(select(PersonEmail).where(PersonEmail.person_id.in_(list(people)))):
        emails_by_person.setdefault(email.person_id, []).append(email)

    skipped: Counter[str] = Counter()
    planned_leads = 0
    created = 0
    for sequence, person_id in leads:
        drafts = drafts_by_sequence.get(sequence.id, {})
        person = people.get(person_id)
        if person is None or any(step not in drafts for step in SEQUENCE_STEPS):
            skipped[SKIP_INCOMPLETE_SEQUENCE] += 1
            continue
        if all(drafts[step].id in existing_draft_ids for step in SEQUENCE_STEPS):
            planned_leads += 1  # a repeat run: this lead is already fully planned
            continue
        verdict = check_eligibility(db, person, context)
        if not verdict.eligible:
            # "No usable address" is the one reason the rep can fix by editing the lead, so it
            # keeps its own code; every other blocking reason is counted as ineligible.
            reason = (
                SKIP_NO_USABLE_EMAIL
                if EligibilityReason.NO_USABLE_EMAIL in verdict.reasons
                else SKIP_INELIGIBLE
            )
            skipped[reason] += 1
            continue
        address = pick_address(emails_by_person.get(person.id, []))
        if address is None:
            skipped[SKIP_NO_USABLE_EMAIL] += 1
            continue
        zone = resolve_zone(person.timezone, person.country, default_zone).zone
        for step in SEQUENCE_STEPS:
            draft = drafts[step]
            if draft.id in existing_draft_ids:
                continue
            db.add(
                OutreachMessage(
                    draft_id=draft.id,
                    campaign_id=campaign.id,
                    person_id=person.id,
                    person_email_id=address.id,
                    mailbox_id=mailbox.id,
                    status=OutreachMessageStatus.PLANNED,
                    planned_for=_provisional_planned_for(step, start, zone, limits.window_start),
                    idempotency_key=idempotency_key(draft.id),
                )
            )
            created += 1
        planned_leads += 1
    db.flush()
    return PlanResult(planned_leads=planned_leads, created_messages=created, skipped=dict(skipped))
