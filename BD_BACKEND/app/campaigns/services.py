"""Campaign creation, submit, retry, add leads, list and detail (M4-B1, M4-B3, T-202).

Needed so a rep can turn a segment or a search into a campaign whose leads carry their M3
eligibility result (D-065 to D-067), with the default follow-up timing (D-082) and the
sending-mailbox default (D-013) recorded. The routes in api.py are thin wrappers; ownership,
status and audit rules live here and are re-checked on each call. Submit moves the campaign to
"generating", creates one sequence per eligible lead and queues one draft job each (the job
itself is campaigns.drafting). Time comes from core.clock only.
"""

import uuid
from collections import Counter
from collections.abc import Callable, Sequence

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record, record_best_effort
from app.campaigns.models import (
    ApprovalRequestScope,
    Campaign,
    CampaignLead,
    CampaignStatus,
    CheckStatus,
    DraftValidationStatus,
    EligibilityResult,
    EmailDraft,
    EmailSequence,
    SequenceStatus,
    ValidationResult,
)
from app.campaigns.schemas import (
    AddedLead,
    CampaignCreate,
    CampaignLeadListResponse,
    CampaignLeadResponse,
    CampaignLeadsAddResponse,
    CampaignListResponse,
    CampaignOwner,
    CampaignResponse,
    ExclusionCount,
    SkippedLead,
)
from app.campaigns.selection import (
    NoSelectedLeadsFoundError,
    SelectedLead,
    resolve_filters,
    select_leads,
    select_leads_by_ids,
)
from app.campaigns.setting_override import apply_override_at_creation
from app.campaigns.signoff import approval_state, is_fully_approved
from app.compliance.contracts import EligibilityReason
from app.core.clock import now
from app.core.models import User, UserRole
from app.core.permissions import is_owner, require_owner
from app.core.visibility import viewable_owner_ids
from app.leads.filters import FilterSet
from app.leads.models import Company, Person

# Narrow seam exception (approved 2026-12-10, T-245): campaigns may import only the read-only
# Mailbox model from outreach, to show each campaign's sender; test_m5_imports.py guards it.
from app.outreach.models import Mailbox

AUDIT_OBJECT_TYPE = "campaign"
DUPLICATE_NAME_MESSAGE = (
    "A campaign with the name '{name}' already exists. Please choose a unique campaign name."
)

# Queues one draft job per sequence id and returns how many it queued. A parameter (not an
# import of the task) so tests record the calls instead of reaching the job queue.
SequenceQueue = Callable[[Sequence[uuid.UUID]], int]

# Statuses in which contacts may be added (T-202): before submit, and from "In review" until the
# campaign is fully approved. Every other status (generating, running, paused, pending admin
# approval, completed, cancelled) is refused.
ADD_LEADS_STATUSES = (
    CampaignStatus.DRAFT,
    CampaignStatus.AWAITING_REVIEW,
    CampaignStatus.WAITING_FOR_APPROVAL,
    CampaignStatus.APPROVED,
)

# D-082: follow-up 1 at +3 calendar days and follow-up 2 at +7 calendar days (rolling weekends
# forward to Monday) from the first email's send date. Dict keys keep their legacy names for
# OpenAPI compatibility; copied onto each campaign so a later settings change never alters it.
FOLLOW_UP_1_BUSINESS_DAY = 3
FOLLOW_UP_2_BUSINESS_DAY = 7


class CampaignNotFoundError(Exception):
    """No such campaign, or the caller may not know it exists (another rep's campaign)."""


class InvalidTargetDateError(Exception):
    """The target completion date is in the past."""


class CampaignNotDraftError(Exception):
    """The campaign is no longer a draft, so it cannot be submitted again."""


class CampaignFullyApprovedError(Exception):
    """Every active lead is approved (or sending is scheduled), so no contact can be added."""


class NoEligibleLeadsError(Exception):
    """The campaign has no eligible lead, so there is nothing to draft."""


class CampaignNotGeneratingError(Exception):
    """The campaign is not generating, so there are no drafts to retry."""


class CampaignNameConflictError(Exception):
    """The normalized campaign name is already used by another campaign."""


def default_sequence_config() -> dict[str, int]:
    """The default sequence timing stored on a new campaign (D-082)."""
    return {
        "follow_up_1_business_day": FOLLOW_UP_1_BUSINESS_DAY,
        "follow_up_2_business_day": FOLLOW_UP_2_BUSINESS_DAY,
    }


def count_exclusions(leads: Sequence[SelectedLead]) -> Counter[EligibilityReason]:
    """Count excluded leads by their first blocking reason; eligible leads are not counted."""
    return Counter(lead.reason for lead in leads if lead.reason is not None)


def can_view_campaign(actor: User, campaign: Campaign) -> bool:
    """Whether the actor may know the campaign exists: its owner, an admin, or a rep
    who was granted read-only view of the owner (T-220)."""
    return (
        is_owner(actor, campaign.owner_id)
        or actor.role == UserRole.ADMIN
        or campaign.owner_id in viewable_owner_ids(actor)
    )


def _load_visible(db: Session, actor: User, campaign_id: uuid.UUID) -> Campaign:
    """Load a campaign the actor may see.

    Raises:
        CampaignNotFoundError: No such campaign, or it is another rep's.
    """
    campaign = db.get(Campaign, campaign_id)
    if campaign is None or not can_view_campaign(actor, campaign):
        raise CampaignNotFoundError
    return campaign


def _stored_counts(
    db: Session, campaign_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, Counter[str | None]]:
    """Count each campaign's stored leads by exclusion reason (None = eligible), in one query."""
    counts: dict[uuid.UUID, Counter[str | None]] = {cid: Counter() for cid in campaign_ids}
    if not campaign_ids:
        return counts
    rows = db.execute(
        select(CampaignLead.campaign_id, CampaignLead.exclusion_reason, func.count())
        .where(CampaignLead.campaign_id.in_(campaign_ids))
        .group_by(CampaignLead.campaign_id, CampaignLead.exclusion_reason)
    )
    for campaign_id, reason, total in rows:
        counts[campaign_id][reason] = total
    return counts


def _approval_counts(
    db: Session, campaign_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, Counter[str]]:
    """Count each campaign's waiting and approved sequences, in one query.

    The counter holds the SequenceStatus values (waiting_for_approval, approved) and, for the
    waiting leads only, how they were requested under the ApprovalRequestScope values ("campaign"
    and "lead", T-235). The two kinds of key never collide, so one counter carries both.
    """
    counts: dict[uuid.UUID, Counter[str]] = {cid: Counter() for cid in campaign_ids}
    if not campaign_ids:
        return counts
    rows = db.execute(
        select(
            CampaignLead.campaign_id,
            EmailSequence.status,
            EmailSequence.approval_request_scope,
            func.count(),
        )
        .join(EmailSequence, EmailSequence.campaign_lead_id == CampaignLead.id)
        .where(
            CampaignLead.campaign_id.in_(campaign_ids),
            EmailSequence.status.in_(
                [SequenceStatus.WAITING_FOR_APPROVAL, SequenceStatus.APPROVED]
            ),
        )
        .group_by(
            CampaignLead.campaign_id, EmailSequence.status, EmailSequence.approval_request_scope
        )
    )
    for campaign_id, status, scope, total in rows:
        counts[campaign_id][status.value] += total
        if status is SequenceStatus.WAITING_FOR_APPROVAL:
            # A waiting lead without a scope (cannot happen after 0031) counts as a lead request.
            counts[campaign_id][scope or ApprovalRequestScope.LEAD.value] += total
    return counts


def _mailboxes_for(db: Session, campaigns: Sequence[Campaign]) -> dict[uuid.UUID, Mailbox]:
    """Load the mailboxes the campaigns send from in one query (no query per campaign, T-245)."""
    mailbox_ids = {c.mailbox_id for c in campaigns if c.mailbox_id is not None}
    if not mailbox_ids:
        return {}
    rows = db.scalars(select(Mailbox).where(Mailbox.id.in_(mailbox_ids)))
    return {mailbox.id: mailbox for mailbox in rows}


def _to_response(
    campaign: Campaign,
    owner: User,
    stored: Counter[str | None],
    approvals: Counter[str],
    mailbox: Mailbox | None = None,
) -> CampaignResponse:
    """Build the API shape from the campaign row, its stored lead counts and its mailbox."""
    eligible = stored.get(None, 0)
    exclusions = [
        ExclusionCount(reason=reason, count=stored[reason.value])
        for reason in EligibilityReason  # declaration order = display order
        if stored.get(reason.value)
    ]
    excluded = sum(item.count for item in exclusions)
    sequence_config: dict[str, int] = dict(campaign.sequence_config)  # type: ignore[call-overload]
    return CampaignResponse(
        id=campaign.id,
        name=campaign.name,
        status=campaign.status,
        owner=CampaignOwner(id=owner.id, email=owner.email),
        mailbox_id=campaign.mailbox_id,
        mailbox_email=mailbox.address if mailbox else None,
        mailbox_display_name=mailbox.display_name if mailbox else None,
        sequence_config=sequence_config,
        target_completion_date=campaign.target_completion_date,
        lead_count=eligible + excluded,
        eligible_count=eligible,
        excluded_count=excluded,
        exclusions=exclusions,
        waiting_for_approval_count=approvals[SequenceStatus.WAITING_FOR_APPROVAL.value],
        waiting_campaign_count=approvals[ApprovalRequestScope.CAMPAIGN.value],
        waiting_lead_count=approvals[ApprovalRequestScope.LEAD.value],
        approved_count=approvals[SequenceStatus.APPROVED.value],
        setting_override_status=campaign.setting_override_status,
        custom_settings=campaign.custom_settings_json,
        setting_override_reason=campaign.setting_override_reason,
        setting_review_note=campaign.setting_review_note,
        created_at=campaign.created_at,
        updated_at=campaign.updated_at,
    )


def _campaign_lead_row(campaign_id: uuid.UUID, lead: SelectedLead) -> CampaignLead:
    """The stored row for one selected person, with the eligibility result recorded (D-067).

    Shared by create_campaign and add_leads so both attach a lead in exactly the same way.
    """
    return CampaignLead(
        campaign_id=campaign_id,
        person_id=lead.person_id,
        eligibility_result=(
            EligibilityResult.ELIGIBLE if lead.reason is None else EligibilityResult.EXCLUDED
        ),
        exclusion_reason=lead.reason.value if lead.reason else None,
    )


def create_campaign(
    db: Session, actor: User, data: CampaignCreate, *, ip_address: str | None = None
) -> CampaignResponse:
    """Create a draft campaign for the actor and store every selected lead with its eligibility.

    The permission (CREATE_CAMPAIGN, rep only) is checked by the route; the actor becomes the
    owner. The mailbox is left empty, which means the owner's own mailbox (D-013); choosing
    another mailbox is the admin's decision per campaign (D-002) and is not a rep input.

    Args:
        db: Open session; committed on success.
        actor: The rep creating the campaign.
        data: Name, lead source (segment, filters or ticked person ids) and optional target date.
        ip_address: Client address for the audit event, if known.

    Raises:
        InvalidTargetDateError: The target date is before today.
        SegmentNotFoundError: The segment is missing or another rep's private one.
        InvalidSegmentFiltersError: The segment's stored filters no longer validate.
        TooManyLeadsError: More leads match than one campaign may hold.
        NoSelectedLeadsFoundError: None of the ticked person ids belongs to an existing lead.
        InvalidCustomSettingsError: `custom_settings` breaks a range, window or cadence rule.
    """
    name = data.name.strip()
    duplicate = db.scalar(
        select(Campaign.id).where(func.lower(func.trim(Campaign.name)) == name.lower()).limit(1)
    )
    if duplicate is not None:
        raise CampaignNameConflictError(DUPLICATE_NAME_MESSAGE.format(name=name))
    if data.target_completion_date and data.target_completion_date < now().date():
        raise InvalidTargetDateError
    if data.person_ids is not None:
        leads = select_leads_by_ids(db, data.person_ids)
    else:
        filters: FilterSet = resolve_filters(db, actor, data.segment_id, data.filters)
        leads = select_leads(db, filters)

    campaign = Campaign(
        name=name,
        owner_id=actor.id,
        sequence_config=default_sequence_config(),
        target_completion_date=data.target_completion_date,
        status=CampaignStatus.DRAFT,
    )
    db.add(campaign)
    try:
        db.flush()
    except IntegrityError as error:
        db.rollback()
        raise CampaignNameConflictError(DUPLICATE_NAME_MESSAGE.format(name=name)) from error
    db.add_all(_campaign_lead_row(campaign.id, lead) for lead in leads)
    db.flush()
    if data.custom_settings is not None:
        # Stored as "pending approval" and the admins are told, but drafting is not blocked: the
        # approval gate is at launch (T-358). Values equal to the global ones change nothing.
        apply_override_at_creation(
            db, actor, campaign, data.custom_settings, data.setting_override_reason
        )

    exclusions = count_exclusions(leads)
    # Ids and counts only: never the name, filter values or any lead detail (m4.md section 6).
    record(
        db,
        action=AuditAction.CAMPAIGN_CREATED,
        actor_user_id=actor.id,
        object_type=AUDIT_OBJECT_TYPE,
        object_id=str(campaign.id),
        summary={
            "source": "segment" if data.segment_id else "filters",
            "lead_count": len(leads),
            "eligible_count": len(leads) - sum(exclusions.values()),
            "excluded_by_reason": {reason.value: n for reason, n in exclusions.items()},
        },
        ip_address=ip_address,
    )
    db.commit()
    return _to_response(
        campaign,
        actor,
        _stored_counts(db, [campaign.id])[campaign.id],
        _approval_counts(db, [campaign.id])[campaign.id],
    )


# Skip reasons of add_leads that are not eligibility reasons (the others are EligibilityReason
# values).
SKIP_ALREADY_IN_CAMPAIGN = "already_in_campaign"
SKIP_NOT_FOUND = "not_found"


def add_leads(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    person_ids: Sequence[uuid.UUID],
    *,
    queue: SequenceQueue,
    ip_address: str | None = None,
) -> CampaignLeadsAddResponse:
    """Attach the eligible people among `person_ids` to the actor's campaign (T-459, T-202).

    Allowed while the campaign is a draft, in review, waiting for approval or approved, and
    refused once it is fully approved or sending has been scheduled or launched. Eligibility
    comes from the same code as create_campaign (`select_leads_by_ids`), so every reason is the
    one a search or a new campaign would give. Unlike creation, which keeps excluded leads as
    "excluded" rows for its counts (D-067), a person who is not eligible is skipped with the
    reason and nothing is stored for them.

    A draft campaign needs nothing more: sequences are created for every eligible lead when it is
    submitted. For a campaign past drafting, in the same transaction, only the newly added
    eligible leads get a generating sequence and the campaign goes back to "generating" (as in
    regenerate_sequence), so the draft job accepts them. After the commit one draft job is
    queued for just those sequences; when it finishes `finalize_campaign` returns the campaign to
    waiting for approval, approved or in review from the other leads' sequences. No other lead's
    sequence, drafts, approval or approval request is touched. If queueing fails the new
    sequences stay "generating" and the owner can use the campaign's retry.

    Args:
        db: Open session; committed on success.
        actor: The campaign's owner.
        campaign_id: The campaign to add to.
        person_ids: The people to add (the schema caps and de-duplicates the list).
        queue: Queues the draft jobs for the given sequence ids (only used past drafting).
        ip_address: Client address for the audit event, if known.

    Raises:
        CampaignNotFoundError: No such campaign, or it is another rep's.
        PermissionDeniedError: A manager or admin can see it but may not edit it (read-only).
        CampaignNotDraftError: The campaign is in a status that does not allow adding (for
            example generating, running or completed); nothing is changed.
        CampaignFullyApprovedError: Every active lead is approved or sending is scheduled;
            nothing is changed.
    """
    campaign = _load_visible(db, actor, campaign_id)
    require_owner(actor, campaign.owner_id)
    # Lock the row so a submit, an approval or a start that runs at the same moment cannot miss
    # the new leads; every status check below happens after the lock.
    db.refresh(campaign, with_for_update=True)
    previous_status = campaign.status
    if previous_status not in ADD_LEADS_STATUSES:
        raise CampaignNotDraftError
    if previous_status is not CampaignStatus.DRAFT and (
        campaign.scheduled_start_at is not None or is_fully_approved(db, campaign.id)
    ):
        raise CampaignFullyApprovedError
    try:
        selected = {lead.person_id: lead for lead in select_leads_by_ids(db, person_ids)}
    except NoSelectedLeadsFoundError:
        selected = {}
    already = set(
        db.scalars(
            select(CampaignLead.person_id).where(
                CampaignLead.campaign_id == campaign.id, CampaignLead.person_id.in_(person_ids)
            )
        )
    )
    added: list[SelectedLead] = []
    skipped: list[SkippedLead] = []
    for person_id in person_ids:  # the request's order, so the answer is easy to match
        lead = selected.get(person_id)
        if lead is None:
            skipped.append(SkippedLead(person_id=person_id, reason=SKIP_NOT_FOUND))
        elif person_id in already:
            skipped.append(SkippedLead(person_id=person_id, reason=SKIP_ALREADY_IN_CAMPAIGN))
        elif lead.reason is not None:
            skipped.append(SkippedLead(person_id=person_id, reason=lead.reason.value))
        else:
            added.append(lead)
    rows = [_campaign_lead_row(campaign.id, lead) for lead in added]
    db.add_all(rows)
    sequence_ids: list[uuid.UUID] = []
    if added and previous_status is not CampaignStatus.DRAFT:
        db.flush()  # gives the new rows their ids
        # Only the new leads: every other sequence of the campaign is left exactly as it is.
        sequence_ids = _create_sequences(db, campaign.id, lead_ids=[row.id for row in rows])
        campaign.status = CampaignStatus.GENERATING
    # Ids and counts only: never an address or a name (the campaign id is the object id, so the
    # entry can be found by campaign like the other campaign events).
    record(
        db,
        action=AuditAction.CAMPAIGN_LEADS_ADDED,
        actor_user_id=actor.id,
        object_type=AUDIT_OBJECT_TYPE,
        object_id=str(campaign.id),
        summary={
            "added_person_ids": [str(lead.person_id) for lead in added],
            "skipped_count": len(skipped),
            "previous_status": previous_status.value,
        },
        ip_address=ip_address,
    )
    db.commit()
    # After the commit, so a worker never meets a sequence that is not saved yet.
    if sequence_ids:
        queue(sequence_ids)
    return CampaignLeadsAddResponse(
        added=[AddedLead(person_id=lead.person_id) for lead in added], skipped=skipped
    )


def _create_sequences(
    db: Session, campaign_id: uuid.UUID, lead_ids: Sequence[uuid.UUID] | None = None
) -> list[uuid.UUID]:
    """Give every eligible lead a generating sequence and return the ids still generating.

    Idempotent: a lead that already has a sequence keeps it (one per lead, enforced by a unique
    constraint), so a repeated call never duplicates anything.

    Args:
        db: Open session; flushed, not committed.
        campaign_id: The campaign whose eligible leads get sequences.
        lead_ids: When given, only these campaign-lead rows are considered (adding contacts to a
            campaign past drafting), so no other lead's sequence is read as new or returned.
    """
    conditions = [
        CampaignLead.campaign_id == campaign_id,
        CampaignLead.eligibility_result == EligibilityResult.ELIGIBLE,
    ]
    if lead_ids is not None:
        conditions.append(CampaignLead.id.in_(lead_ids))
    eligible_leads = select(CampaignLead.id).where(*conditions)
    already = set(
        db.scalars(
            select(EmailSequence.campaign_lead_id).where(
                EmailSequence.campaign_lead_id.in_(eligible_leads)
            )
        )
    )
    db.add_all(
        EmailSequence(campaign_lead_id=lead_id, status=SequenceStatus.GENERATING)
        for lead_id in db.scalars(eligible_leads).all()
        if lead_id not in already
    )
    db.flush()
    return list(
        db.scalars(
            select(EmailSequence.id).where(
                EmailSequence.campaign_lead_id.in_(eligible_leads),
                EmailSequence.status == SequenceStatus.GENERATING,
            )
        )
    )


def submit_campaign(
    db: Session, actor: User, campaign_id: uuid.UUID, *, queue: SequenceQueue
) -> CampaignResponse:
    """Move the actor's draft campaign to "generating" and queue one draft job per eligible lead.

    The sequences are committed before the jobs are queued, so a worker never meets a sequence
    that does not exist yet. If queueing then fails, the campaign stays "generating" and the
    owner can re-queue with retry_campaign.

    Args:
        db: Open session; committed before the jobs are queued.
        actor: The campaign's owner.
        campaign_id: The campaign to submit.
        queue: Queues the draft jobs for the given sequence ids.

    Raises:
        CampaignNotFoundError: No such campaign, or it is another rep's.
        PermissionDeniedError: An admin can see it but may not submit (read-only).
        CampaignNotDraftError: The campaign was already submitted.
        NoEligibleLeadsError: Every selected lead is excluded, so nothing could be drafted.
    """
    campaign = _load_visible(db, actor, campaign_id)
    require_owner(actor, campaign.owner_id)
    if campaign.status is not CampaignStatus.DRAFT:
        raise CampaignNotDraftError
    stored = _stored_counts(db, [campaign.id])[campaign.id]
    if not stored.get(None, 0):
        raise NoEligibleLeadsError
    campaign.status = CampaignStatus.GENERATING
    sequence_ids = _create_sequences(db, campaign.id)
    # Activity timeline (T-537): "drafting started". Best effort, so it never blocks the submit.
    record_best_effort(
        db,
        action=AuditAction.CAMPAIGN_SUBMITTED,
        actor_user_id=actor.id,
        object_type=AUDIT_OBJECT_TYPE,
        object_id=str(campaign.id),
        summary={"eligible_count": stored.get(None, 0), "sequences": len(sequence_ids)},
    )
    db.commit()
    queue(sequence_ids)
    return _to_response(
        campaign,
        actor,
        stored,
        Counter(),
        _mailboxes_for(db, [campaign]).get(campaign.mailbox_id) if campaign.mailbox_id else None,
    )


def retry_campaign(
    db: Session, actor: User, campaign_id: uuid.UUID, *, queue: SequenceQueue
) -> CampaignResponse:
    """Queue the draft job again for every sequence still generating (for example after an outage).

    A sequence that already has a waiting job is skipped by the queueing lock, so calling this
    twice never doubles the work.

    Raises:
        CampaignNotFoundError: No such campaign, or it is another rep's.
        PermissionDeniedError: An admin can see it but may not retry (read-only).
        CampaignNotGeneratingError: The campaign is not generating, so there is nothing to retry.
    """
    campaign = _load_visible(db, actor, campaign_id)
    require_owner(actor, campaign.owner_id)
    if campaign.status is not CampaignStatus.GENERATING:
        raise CampaignNotGeneratingError
    sequence_ids = _create_sequences(db, campaign.id)
    # Activity timeline (T-537): "drafting retried". Best effort, so it never blocks the retry.
    record_best_effort(
        db,
        action=AuditAction.CAMPAIGN_DRAFTING_RETRIED,
        actor_user_id=actor.id,
        object_type=AUDIT_OBJECT_TYPE,
        object_id=str(campaign.id),
        summary={"sequences": len(sequence_ids)},
    )
    db.commit()
    queue(sequence_ids)
    return _to_response(
        campaign,
        actor,
        _stored_counts(db, [campaign.id])[campaign.id],
        _approval_counts(db, [campaign.id])[campaign.id],
        _mailboxes_for(db, [campaign]).get(campaign.mailbox_id) if campaign.mailbox_id else None,
    )


def list_campaigns(db: Session, actor: User) -> CampaignListResponse:
    """List the campaigns the actor may see, newest first.

    A rep sees their own and, read-only, those of reps granted to them (T-220); admins
    see every campaign, read-only.
    """
    stmt = select(Campaign, User).join(User, User.id == Campaign.owner_id)
    if actor.role != UserRole.ADMIN:
        stmt = stmt.where(Campaign.owner_id.in_(viewable_owner_ids(actor)))
    rows = db.execute(stmt.order_by(Campaign.created_at.desc(), Campaign.id)).all()
    ids = [campaign.id for campaign, _ in rows]
    counts = _stored_counts(db, ids)
    approvals = _approval_counts(db, ids)
    mailboxes = _mailboxes_for(db, [campaign for campaign, _ in rows])
    return CampaignListResponse(
        items=[
            _to_response(
                campaign,
                owner,
                counts[campaign.id],
                approvals[campaign.id],
                mailboxes.get(campaign.mailbox_id) if campaign.mailbox_id else None,
            )
            for campaign, owner in rows
        ]
    )


def get_campaign(db: Session, actor: User, campaign_id: uuid.UUID) -> CampaignResponse:
    """Return one campaign the actor may see.

    Raises:
        CampaignNotFoundError: No such campaign, or it is another rep's.
    """
    campaign = _load_visible(db, actor, campaign_id)
    owner = db.get(User, campaign.owner_id)
    assert owner is not None  # owner_id is RESTRICT, so the owner row always exists
    return _to_response(
        campaign,
        owner,
        _stored_counts(db, [campaign.id])[campaign.id],
        _approval_counts(db, [campaign.id])[campaign.id],
        _mailboxes_for(db, [campaign]).get(campaign.mailbox_id) if campaign.mailbox_id else None,
    )


def open_warning_counts(db: Session, sequence_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, int]:
    """Count the drafts per sequence that still carry an OPEN warning, in one query (T-653).

    A draft is in the WARNING state when no failure is left unignored (an ignored failure reads as
    a warning, see `review._draft_status_of`). It only counts here when at least one of its
    non-passed checks has not been ignored. A draft whose every issue was ignored counts as
    resolved, so the lead list shows it as Ready. This is display only: approval and sending read
    the draft's own `validation_status`, which this does not change. Sequences with no open
    warning are absent from the result.
    """
    if not sequence_ids:
        return {}
    rows = db.execute(
        select(EmailDraft.sequence_id, func.count(func.distinct(EmailDraft.id)))
        .join(ValidationResult, ValidationResult.draft_id == EmailDraft.id)
        .where(
            EmailDraft.sequence_id.in_(sequence_ids),
            EmailDraft.validation_status == DraftValidationStatus.WARNING,
            ValidationResult.status != CheckStatus.PASSED,
            ValidationResult.ignored_at.is_(None),
        )
        .group_by(EmailDraft.sequence_id)
    ).all()
    return {sequence_id: count for sequence_id, count in rows}


def _draft_check_counts(
    db: Session, sequence_ids: Sequence[uuid.UUID]
) -> dict[tuple[uuid.UUID, DraftValidationStatus], int]:
    """Count open-warning and failed drafts per sequence, in two queries for the whole page."""
    if not sequence_ids:
        return {}
    rows = db.execute(
        select(EmailDraft.sequence_id, func.count())
        .where(
            EmailDraft.sequence_id.in_(sequence_ids),
            EmailDraft.validation_status == DraftValidationStatus.FAILED,
        )
        .group_by(EmailDraft.sequence_id)
    ).all()
    counts = {(sequence_id, DraftValidationStatus.FAILED): count for sequence_id, count in rows}
    for sequence_id, count in open_warning_counts(db, sequence_ids).items():
        counts[(sequence_id, DraftValidationStatus.WARNING)] = count
    return counts


def ignored_check_counts(db: Session, sequence_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, int]:
    """Count the checks a person chose to ignore per sequence, in one query (T-347).

    Sequences with no ignored check are absent from the result.
    """
    if not sequence_ids:
        return {}
    rows = db.execute(
        select(EmailDraft.sequence_id, func.count())
        .join(ValidationResult, ValidationResult.draft_id == EmailDraft.id)
        .where(EmailDraft.sequence_id.in_(sequence_ids), ValidationResult.ignored_at.is_not(None))
        .group_by(EmailDraft.sequence_id)
    ).all()
    return {sequence_id: count for sequence_id, count in rows}


def list_campaign_leads(
    db: Session, actor: User, campaign_id: uuid.UUID, *, limit: int, offset: int
) -> CampaignLeadListResponse:
    """Return one page of a campaign's leads with their eligibility and drafting progress.

    No email, phone or LinkedIn value is returned: the screen needs the name, the company and
    the status only.

    Raises:
        CampaignNotFoundError: No such campaign, or it is another rep's.
    """
    campaign = _load_visible(db, actor, campaign_id)
    total = db.scalar(
        select(func.count())
        .select_from(CampaignLead)
        .where(CampaignLead.campaign_id == campaign.id)
    )
    ready_count = db.scalar(
        select(func.count())
        .select_from(EmailSequence)
        .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
        .where(
            CampaignLead.campaign_id == campaign.id,
            EmailSequence.status == SequenceStatus.READY,
        )
    )
    rows = db.execute(
        select(CampaignLead, Person, Company, EmailSequence)
        .join(Person, Person.id == CampaignLead.person_id)
        .outerjoin(Company, Company.id == Person.company_id)
        .outerjoin(EmailSequence, EmailSequence.campaign_lead_id == CampaignLead.id)
        .where(CampaignLead.campaign_id == campaign.id)
        .order_by(Person.last_name, Person.first_name, CampaignLead.id)
        .limit(limit)
        .offset(offset)
    ).all()
    check_counts = _draft_check_counts(
        db, [sequence.id for _, _, _, sequence in rows if sequence is not None]
    )
    ignored_counts = ignored_check_counts(
        db, [sequence.id for _, _, _, sequence in rows if sequence is not None]
    )
    items = [
        CampaignLeadResponse(
            person_id=person.id,
            name=f"{person.first_name} {person.last_name or ''}".strip(),
            title=person.title,
            company_name=company.name if company else None,
            eligibility_result=lead.eligibility_result,
            exclusion_reason=(
                EligibilityReason(lead.exclusion_reason) if lead.exclusion_reason else None
            ),
            sequence_id=sequence.id if sequence else None,
            sequence_status=sequence.status if sequence else None,
            approval_state=approval_state(sequence) if sequence else None,
            approval_feedback=sequence.approval_feedback if sequence else None,
            approval_request_scope=sequence.approval_request_scope if sequence else None,
            warning_count=(
                check_counts.get((sequence.id, DraftValidationStatus.WARNING), 0) if sequence else 0
            ),
            failure_count=(
                check_counts.get((sequence.id, DraftValidationStatus.FAILED), 0) if sequence else 0
            ),
            ignored_count=ignored_counts.get(sequence.id, 0) if sequence else 0,
        )
        for lead, person, company, sequence in rows
    ]
    return CampaignLeadListResponse(
        items=items, total=total or 0, ready_count=ready_count or 0, limit=limit, offset=offset
    )
