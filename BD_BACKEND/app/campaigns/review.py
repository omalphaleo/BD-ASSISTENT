"""Review of drafted sequences and the per-lead approval flow (M4-B4, T-211, T-222, T-224).

Needed because a human gate must stand between AI drafts and anything that could ever be sent
(D-090, D-091). The admin is that approver, lead by lead: the owning rep reviews and edits a
lead's emails, then requests approval for that lead; the admin approves it or sends it back with
feedback; only an approved lead can be sent to. Other leads are never affected. Every rule lives
here and is re-checked on each call: the owner alone changes a sequence (an admin only reads), an
edit carries AI sections only and the final text is always rebuilt by the drafting engine's
composer (never concatenated here), every edit is re-validated, and a failed check blocks
approval. The engine is reached only through the contract (`DraftingEngine`); the routes in
review_api.py are thin wrappers. Here "approved" is the end of the line: nothing is queued or sent
here. M5 plans and sends from the outreach module, which sends only approved leads.
"""

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.ai import validators
from app.ai.contracts import (
    DraftedEmail,
    DraftingEngine,
    EmailAssistRequest,
    EmailAssistTurn,
    ValidationRequest,
)
from app.audit.services import AuditAction, record
from app.campaigns.attachments import attachment_names_for_step, attachments_for_step
from app.campaigns.drafting import (
    STEPS,
    build_lead_facts,
    build_rep_signature,
    spans_as_json,
)
from app.campaigns.models import (
    ApprovalRequestScope,
    Campaign,
    CampaignLead,
    CampaignStatus,
    CheckStatus,
    DraftValidationStatus,
    EmailDraft,
    EmailSequence,
    SequenceStatus,
    ValidationResult,
    ValidatorCheck,
)
from app.campaigns.review_schemas import (
    CheckResultResponse,
    EmailAiAssistRequest,
    EmailAiAssistResponse,
    EmailDetail,
    GuidanceResponse,
    SequenceDetail,
    SequenceListResponse,
    SequenceSummary,
    UsedKnowledgeItem,
)
from app.campaigns.services import (
    CampaignNotFoundError,
    can_view_campaign,
    ignored_check_counts,
    open_warning_counts,
)
from app.campaigns.signoff import (
    APPROVAL_FLOW_STATUSES,
    approval_state,
    clear_lead_approval,
    refresh_campaign_status,
)
from app.compliance.contracts import EligibilityReason
from app.content.company_profile import read_company_profile
from app.content.models import KnowledgeCandidate, KnowledgeItem, KnowledgeSource
from app.core.clock import now
from app.core.models import User, UserRole
from app.core.permissions import PermissionDeniedError, require_owner
from app.core.visibility import viewable_owner_ids
from app.leads.models import Company, Person, PersonEmail

# Queues the draft job again with the rep's feedback (campaigns.tasks.queue_draft_sequences).
RegenerateQueue = Callable[[Sequence[uuid.UUID], str | None], int]

# A sequence the rep can still work on: edit, regenerate or reject.
REVIEWABLE = (SequenceStatus.READY, SequenceStatus.NEEDS_ATTENTION)
CHECK_ORDER = {check: index for index, check in enumerate(ValidatorCheck)}
# Checks 1 and 9 can never be ignored, and are the only ones that can Fail (T-347, D-066, D-091).
HARD_BLOCK_CHECKS = validators.HARD_BLOCK_CHECKS


def _can_ignore(check_id: ValidatorCheck, status: CheckStatus) -> bool:
    """A failed or warning check other than the two hard-blocking ones may be ignored.

    A warning never blocks approval, but ignoring it dismisses its highlight and keeps the lead
    flagged, so reviewers see what was waved through.
    """
    return status is not CheckStatus.PASSED and check_id not in HARD_BLOCK_CHECKS


def _draft_status_of(results: Sequence[ValidationResult]) -> DraftValidationStatus:
    """The draft's status from its stored results; an ignored failure counts as a warning.

    That keeps every existing gate (approve, bulk approve, status sync) correct without each one
    knowing about ignores: only a failure nobody dismissed still reads as FAILED (T-347).
    """
    if any(r.status is CheckStatus.FAILED and r.ignored_at is None for r in results):
        return DraftValidationStatus.FAILED
    if any(r.status is not CheckStatus.PASSED for r in results):
        return DraftValidationStatus.WARNING
    return DraftValidationStatus.PASSED


# Campaign states in which messages may exist in the send queue, so an approval cannot be undone.
STARTED_CAMPAIGN_STATUSES = (
    CampaignStatus.RUNNING,
    CampaignStatus.PAUSED,
    CampaignStatus.COMPLETED,
)


class SequenceNotFoundError(Exception):
    """No such sequence, or it belongs to another rep's campaign."""


class DraftNotFoundError(Exception):
    """The sequence has no draft for that step (for example it needed attention without drafts)."""


class SequenceNotReviewableError(Exception):
    """The sequence is not in a state the action needs (for example it is still generating)."""


class ApprovalBlockedError(Exception):
    """A check failed, so the sequence cannot be approved until it is fixed or regenerated."""


class CheckNotIgnorableError(Exception):
    """Ignore was asked for a hard-blocking check (1 or 9) or for a check that passed."""


class NotRejectedError(Exception):
    """Undo cancel was asked for a sequence that is not cancelled."""


class UndoAfterStartError(Exception):
    """Undo was asked after the campaign started sending (running, paused or completed)."""


class SignOffNotPossibleError(Exception):
    """The campaign is not in the approval flow (still generating, running or finished)."""


class ApprovalNotRequestedError(Exception):
    """The admin acted on a rep's lead that has no open approval request."""


class ApprovalNotRequestableError(Exception):
    """The rep cannot request approval: the lead is already approved or its emails are not Ready."""


class SectionNotEditableError(Exception):
    """The request named a fixed or unknown section; only AI sections can be edited."""


@dataclass(slots=True)
class _Context:
    """A sequence with everything the review needs to know about it."""

    sequence: EmailSequence
    campaign: Campaign
    person: Person
    company: Company | None
    owner: User


# --------------------------------------------------------------------------- loading


def _load(db: Session, actor: User, sequence_id: uuid.UUID, *, lock: bool = False) -> _Context:
    """Load a sequence the actor may see.

    Args:
        db: Open session.
        actor: The signed-in user.
        sequence_id: The sequence to load.
        lock: Take a row lock on the sequence (used by every write).

    Raises:
        SequenceNotFoundError: No such sequence, or it is another rep's.
    """
    stmt = select(EmailSequence).where(EmailSequence.id == sequence_id)
    sequence = db.scalars(stmt.with_for_update() if lock else stmt).one_or_none()
    lead = db.get(CampaignLead, sequence.campaign_lead_id) if sequence else None
    campaign = db.get(Campaign, lead.campaign_id) if lead else None
    if sequence is None or lead is None or campaign is None:
        raise SequenceNotFoundError
    if not can_view_campaign(actor, campaign):
        raise SequenceNotFoundError
    person = db.get(Person, lead.person_id)
    owner = db.get(User, campaign.owner_id)
    if person is None or owner is None:  # cannot happen: both foreign keys are enforced
        raise SequenceNotFoundError
    company = db.get(Company, person.company_id) if person.company_id else None
    return _Context(sequence, campaign, person, company, owner)


def _drafts(db: Session, sequence: EmailSequence) -> list[EmailDraft]:
    """The sequence's drafts in step order."""
    drafts = db.scalars(select(EmailDraft).where(EmailDraft.sequence_id == sequence.id)).all()
    return sorted(drafts, key=lambda draft: STEPS.index(draft.step))


def _draft_for(db: Session, sequence: EmailSequence, step: int) -> EmailDraft:
    """The draft of step 1 to 3.

    Raises:
        DraftNotFoundError: The step is out of range or the sequence has no such draft.
    """
    if not 1 <= step <= len(STEPS):
        raise DraftNotFoundError
    draft = db.scalars(
        select(EmailDraft).where(
            EmailDraft.sequence_id == sequence.id, EmailDraft.step == STEPS[step - 1]
        )
    ).one_or_none()
    if draft is None:
        raise DraftNotFoundError
    return draft


# --------------------------------------------------------------------------- views


def _recipient_email(db: Session, person_id: uuid.UUID) -> str | None:
    """The lead's address shown on the review page: primary first, bounced ones last."""
    return db.scalars(
        select(PersonEmail.address)
        .where(PersonEmail.person_id == person_id)
        .order_by(PersonEmail.is_invalid, PersonEmail.is_primary.desc(), PersonEmail.created_at)
        .limit(1)
    ).first()


def _summary(
    ctx: _Context,
    drafts: Sequence[EmailDraft],
    lead_email: str | None = None,
    ignored_count: int = 0,
    open_warning_drafts: int | None = None,
) -> SequenceSummary:
    """The queue row of a sequence, with its warning and failure counts.

    Args:
        ctx: The sequence with its campaign, lead and owner.
        drafts: The sequence's drafts, for the counts.
        lead_email: The lead's address; only the detail view looks it up.
        ignored_count: How many checks a reviewer ignored instead of fixing (T-347).
        open_warning_drafts: Drafts with a warning nobody ignored (T-653); None counts every draft
            in the WARNING state.
    """
    statuses = [draft.validation_status for draft in drafts]
    return SequenceSummary(
        id=ctx.sequence.id,
        campaign_id=ctx.campaign.id,
        campaign_name=ctx.campaign.name,
        owner_id=ctx.campaign.owner_id,
        status=ctx.sequence.status,
        lead_name=f"{ctx.person.first_name} {ctx.person.last_name or ''}".strip(),
        lead_id=ctx.person.id,
        lead_title=ctx.person.title,
        lead_email=lead_email,
        ignored_count=ignored_count,
        company_name=ctx.company.name if ctx.company else None,
        warning_count=(
            statuses.count(DraftValidationStatus.WARNING)
            if open_warning_drafts is None
            else open_warning_drafts
        ),
        failure_count=statuses.count(DraftValidationStatus.FAILED),
        updated_at=ctx.sequence.updated_at,
        approval_state=approval_state(ctx.sequence),
        approval_feedback=ctx.sequence.approval_feedback,
        approval_request_note=ctx.sequence.approval_request_note,
    )


def _detail(db: Session, ctx: _Context) -> SequenceDetail:
    """The whole sequence as the review screen shows it."""
    drafts = _drafts(db, ctx.sequence)
    results = db.scalars(
        select(ValidationResult).where(ValidationResult.draft_id.in_([d.id for d in drafts]))
    ).all()
    emails = [
        EmailDetail(
            step=STEPS.index(draft.step) + 1,
            subject=draft.subject,
            body=draft.body or "",
            ai_sections={str(k): str(v) for k, v in dict(draft.ai_sections).items()},
            validation_status=draft.validation_status,
            checks=[
                CheckResultResponse.model_validate(
                    {
                        "check": r.check_id,
                        "status": r.status,
                        "message": r.message,
                        "spans": r.spans,
                        "ignored": r.ignored_at is not None,
                        "can_ignore": _can_ignore(r.check_id, r.status),
                    }
                )
                for r in sorted(results, key=lambda r: CHECK_ORDER[r.check_id])
                if r.draft_id == draft.id
            ],
            has_history=bool(draft.edit_history),
        )
        for draft in drafts
    ]
    guidance = ctx.sequence.guidance
    return SequenceDetail(
        summary=_summary(
            ctx,
            drafts,
            _recipient_email(db, ctx.person.id),
            sum(1 for r in results if r.ignored_at is not None),
            open_warning_drafts=len(
                {
                    r.draft_id
                    for r in results
                    if r.ignored_at is None
                    and r.status is not CheckStatus.PASSED
                    and next(d for d in drafts if d.id == r.draft_id).validation_status
                    is DraftValidationStatus.WARNING
                }
            ),
        ),
        emails=emails,
        guidance=GuidanceResponse(
            voice_tone=guidance.get("voice_tone"),
            size_profile=guidance.get("size_profile"),
            industry_profile=guidance.get("industry_profile"),
        )
        if isinstance(guidance, dict)
        else None,
        used_knowledge_items=_used_knowledge_items(db, ctx.sequence.used_knowledge_item_ids),
    )


def _used_knowledge_items(db: Session, stored_ids: object) -> list[UsedKnowledgeItem]:
    """Title and source name of each knowledge item the draft used, in the recorded order.

    An id whose item was deleted since is skipped. The source name comes from the candidate the
    item was approved from; an item added by hand, or whose source was deleted, has none.
    """
    if not isinstance(stored_ids, list):
        return []
    ids = [uuid.UUID(value) for value in stored_ids if isinstance(value, str)]
    if not ids:
        return []
    title_rows = db.execute(
        select(KnowledgeItem.id, KnowledgeItem.title).where(KnowledgeItem.id.in_(ids))
    ).all()
    titles = {item_id: title for item_id, title in title_rows}
    source_names: dict[uuid.UUID, str] = {}
    for item_id, name in db.execute(
        select(KnowledgeCandidate.knowledge_item_id, KnowledgeSource.name)
        .join(KnowledgeSource, KnowledgeSource.id == KnowledgeCandidate.source_id)
        .where(KnowledgeCandidate.knowledge_item_id.in_(ids))
        .order_by(KnowledgeCandidate.created_at)
    ).all():
        source_names.setdefault(item_id, name)
    return [
        UsedKnowledgeItem(id=item_id, title=titles[item_id], source_name=source_names.get(item_id))
        for item_id in ids
        if item_id in titles
    ]


def get_sequence(db: Session, actor: User, sequence_id: uuid.UUID) -> SequenceDetail:
    """Return one sequence for review (the owner, or read-only for an admin).

    Raises:
        SequenceNotFoundError: No such sequence, or it is another rep's.
    """
    return _detail(db, _load(db, actor, sequence_id))


def list_sequences(
    db: Session,
    actor: User,
    *,
    campaign_id: uuid.UUID | None,
    status: SequenceStatus | None,
    limit: int,
    offset: int,
) -> SequenceListResponse:
    """One page of the review queue: a rep's own sequences, or all of them for an admin.

    Args:
        db: Open session.
        actor: The signed-in user.
        campaign_id: Only this campaign's sequences, or None for all.
        status: Only sequences in this status, or None for all.
        limit: Page size.
        offset: Rows to skip.
    """
    conditions = []
    if actor.role != UserRole.ADMIN:
        conditions.append(Campaign.owner_id.in_(viewable_owner_ids(actor)))
    if campaign_id is not None:
        conditions.append(Campaign.id == campaign_id)
    if status is not None:
        conditions.append(EmailSequence.status == status)
    base = (
        select(EmailSequence, Campaign, Person, Company)
        .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
        .join(Campaign, Campaign.id == CampaignLead.campaign_id)
        .join(Person, Person.id == CampaignLead.person_id)
        .outerjoin(Company, Company.id == Person.company_id)
        .where(*conditions)
    )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.execute(
        base.order_by(Person.last_name, Person.first_name, EmailSequence.id)
        .limit(limit)
        .offset(offset)
    ).all()
    drafts_by_sequence: dict[uuid.UUID, list[EmailDraft]] = {}
    if rows:
        page_ids = [sequence.id for sequence, *_ in rows]
        for draft in db.scalars(select(EmailDraft).where(EmailDraft.sequence_id.in_(page_ids))):
            drafts_by_sequence.setdefault(draft.sequence_id, []).append(draft)
    ignored_counts = ignored_check_counts(db, [sequence.id for sequence, *_ in rows])
    open_warnings = open_warning_counts(db, [sequence.id for sequence, *_ in rows])
    items = [
        _summary(
            _Context(sequence, campaign, person, company, actor),
            drafts_by_sequence.get(sequence.id, []),
            ignored_count=ignored_counts.get(sequence.id, 0),
            open_warning_drafts=open_warnings.get(sequence.id, 0),
        )
        for sequence, campaign, person, company in rows
    ]
    return SequenceListResponse(items=items, total=total)


# --------------------------------------------------------------------------- validation


def _validate_draft(
    db: Session,
    engine: DraftingEngine,
    ctx: _Context,
    draft: EmailDraft,
    *,
    keep_ignores: bool = False,
) -> DraftValidationStatus:
    """Run the nine checks on a stored draft and store the new results; return its status.

    The old results of the draft are replaced, so the screen never shows a stale check.
    `keep_ignores` carries earlier Ignore decisions over to checks that still fail (the
    approval re-check, T-347); after an edit it stays False because the text changed.
    """
    email = DraftedEmail(
        step=STEPS.index(draft.step) + 1,
        subject=draft.subject or "",
        ai_sections={str(k): str(v) for k, v in dict(draft.ai_sections).items()},
        body=draft.body or "",
    )
    return _store_outcomes(db, engine, ctx, draft, email, keep_ignores=keep_ignores)


def _store_outcomes(
    db: Session,
    engine: DraftingEngine,
    ctx: _Context,
    draft: EmailDraft,
    email: DraftedEmail,
    *,
    keep_ignores: bool = False,
) -> DraftValidationStatus:
    """Validate the email through the engine and replace the draft's stored results.

    With `keep_ignores`, a check that was ignored before and still fails stays ignored; a check
    that now passes, or a hard-blocking one, never keeps the flag (T-347).
    """
    allowed_ids = tuple(uuid.UUID(item) for item in (ctx.sequence.knowledge_item_ids or []))
    outcomes = engine.validate_email(
        db,
        ValidationRequest(
            draft=email,
            lead=build_lead_facts(ctx.person, ctx.company),
            allowed_knowledge_item_ids=allowed_ids,
            person_id=ctx.person.id,
            # The draft is already in this campaign, so its own contact must not trip
            # cooling-off (D-082, same rule as follow-up sends; T-336).
            ignored_eligibility_reasons=frozenset({EligibilityReason.COOLING_OFF}),
            # Only the first email carries the campaign's files (T-218).
            attachment_names=attachment_names_for_step(
                db, ctx.campaign.id, STEPS.index(draft.step) + 1
            ),
        ),
    )
    earlier_ignores = (
        {
            r.check_id: (r.ignored_at, r.ignored_by_user_id)
            for r in db.scalars(
                select(ValidationResult).where(
                    ValidationResult.draft_id == draft.id, ValidationResult.ignored_at.is_not(None)
                )
            )
        }
        if keep_ignores
        else {}
    )
    db.execute(delete(ValidationResult).where(ValidationResult.draft_id == draft.id))
    stored = []
    for outcome in outcomes:
        check_id = ValidatorCheck(outcome.check.value)
        status = CheckStatus(outcome.status.value)
        ignored_at, ignored_by = (
            earlier_ignores.get(check_id, (None, None))
            if _can_ignore(check_id, status)
            else (None, None)
        )
        stored.append(
            ValidationResult(
                draft_id=draft.id,
                check_id=check_id,
                status=status,
                message=outcome.message,
                spans=spans_as_json(outcome),
                ignored_at=ignored_at,
                ignored_by_user_id=ignored_by,
            )
        )
    db.add_all(stored)
    draft.validation_status = _draft_status_of(stored)
    return draft.validation_status


def _sync_status(sequence: EmailSequence, drafts: Sequence[EmailDraft]) -> None:
    """Needs attention when a draft failed (this also closes an open request), else Ready again.

    A lead that is waiting for approval (an admin edited it while reviewing) or approved keeps
    its status when no check failed; a failed check blocks approval.
    """
    failed = any(d.validation_status is DraftValidationStatus.FAILED for d in drafts)
    if failed:
        sequence.status = SequenceStatus.NEEDS_ATTENTION
        sequence.approval_requested_at = None
        sequence.approval_request_scope = None
        sequence.approval_request_note = None
    elif sequence.status is SequenceStatus.NEEDS_ATTENTION:
        sequence.status = SequenceStatus.READY


def _require_reviewable(
    ctx: _Context, actor: User, *, admin_may_edit: bool = False, allow_approved: bool = False
) -> None:
    """The actor must own the campaign and the sequence must still be open for review.

    Args:
        ctx: The loaded sequence.
        actor: The signed-in user.
        admin_may_edit: True for edit-type actions (edit, AI assist, regenerate), which an admin
            may also do on any rep's sequence (T-206), including one waiting for approval, which
            the rep can no longer change. Reject stays owner-only.
        allow_approved: True for edit-type actions: an approved lead that has not been sent may
            still be changed; the change takes its approval away (T-224).

    Raises:
        PermissionDeniedError: An admin on an owner-only action, or another user.
        SequenceNotReviewableError: The sequence is generating, waiting (for the rep), approved
            and not reopenable, or rejected.
    """
    admin_editing = admin_may_edit and actor.role is UserRole.ADMIN
    if not admin_editing:
        require_owner(actor, ctx.campaign.owner_id)
    status = ctx.sequence.status
    if status in REVIEWABLE:
        return
    if admin_editing and status is SequenceStatus.WAITING_FOR_APPROVAL:
        return
    reopenable = (
        allow_approved
        and status is SequenceStatus.APPROVED
        and ctx.campaign.status in APPROVAL_FLOW_STATUSES
    )
    if not reopenable:
        raise SequenceNotReviewableError


def _require_owner_or_admin(actor: User, ctx: _Context) -> None:
    """Monitor edits of a held email: the owner rep or any admin (T-337).

    Raises:
        PermissionDeniedError: an admin, or a rep who does not own the campaign.
    """
    if actor.role is not UserRole.ADMIN:
        require_owner(actor, ctx.campaign.owner_id)


def _require_in_approval_flow(ctx: _Context) -> None:
    """The lead's campaign must be inside the approval flow.

    Raises:
        SignOffNotPossibleError: The campaign is still generating, running, finished or cancelled.
    """
    if ctx.campaign.status not in APPROVAL_FLOW_STATUSES:
        raise SignOffNotPossibleError


@dataclass(frozen=True)
class ApprovalBatch:
    """Outcome of a whole-campaign approval action (T-235).

    Attributes:
        campaign: The campaign after the action (its status is already refreshed).
        changed: Leads that were requested or approved.
        skipped: Leads left as they were: not Ready or already waiting (request), or whose final
            check failed and went to Needs attention (approve).
    """

    campaign: Campaign
    changed: int
    skipped: int


def _mark_requested(
    db: Session,
    ctx: _Context,
    actor: User,
    scope: ApprovalRequestScope,
    ip_address: str | None,
    note: str | None = None,
    *,
    action_id: uuid.UUID,
) -> None:
    """Open one lead's approval request with the given scope and write its audit event.

    `action_id` is shared by every row one click writes, so the activity log can show a
    whole-campaign request once (T-669).

    `note` is the rep's optional message to the admin (T-247); it is stored on the sequence but
    deliberately not put in the audit event (only whether there is one, T-537).

    Shared by the per-lead request and the whole-campaign request so both apply exactly the same
    change and write the same audit entry. The caller has already checked ownership, the approval
    flow and that the lead is Ready, and refreshes the campaign status afterwards.
    """
    ctx.sequence.status = SequenceStatus.WAITING_FOR_APPROVAL
    ctx.sequence.approval_requested_at = now()
    ctx.sequence.approval_request_scope = scope.value
    ctx.sequence.approval_request_note = note
    ctx.sequence.approval_feedback = None
    record(
        db,
        action=AuditAction.SEQUENCE_APPROVAL_REQUESTED,
        actor_user_id=actor.id,
        object_type="email_sequence",
        object_id=str(ctx.sequence.id),
        # T-537: the activity timeline shows how the request was made, never the note's text.
        summary={"scope": scope.value, "has_note": bool(note), "action_id": str(action_id)},
        ip_address=ip_address,
    )


def _lock_campaign(db: Session, actor: User, campaign_id: uuid.UUID) -> Campaign:
    """Load a campaign the actor may see and lock its row for the batch.

    Raises:
        CampaignNotFoundError: No such campaign, or it is another rep's.
    """
    campaign = db.scalars(
        select(Campaign).where(Campaign.id == campaign_id).with_for_update()
    ).one_or_none()
    if campaign is None or not can_view_campaign(actor, campaign):
        raise CampaignNotFoundError
    return campaign


def _campaign_sequence_ids(
    db: Session, campaign_id: uuid.UUID, status: SequenceStatus | None = None
) -> list[uuid.UUID]:
    """Ids of the campaign's sequences (optionally one status only), in a stable order."""
    stmt = (
        select(EmailSequence.id)
        .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
        .where(CampaignLead.campaign_id == campaign_id)
        .order_by(EmailSequence.id)
    )
    if status is not None:
        stmt = stmt.where(EmailSequence.status == status)
    return list(db.scalars(stmt))


def request_approval_all(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    *,
    ip_address: str | None = None,
    commit: bool = True,
) -> ApprovalBatch:
    """The owning rep asks the admin to approve every eligible lead at once (T-235).

    Uses exactly the per-lead rules: a lead is eligible when it is Ready; leads that are already
    waiting, approved, generating or in need of attention are left alone. Each requested lead gets
    scope 'campaign' and its own audit event. Everything happens in one transaction.

    Args:
        commit: False when the caller adds more rows (the admin alert) and commits itself.

    Raises:
        CampaignNotFoundError: No such campaign, or it is another rep's.
        PermissionDeniedError: Only the owner may request (admins may not).
        SignOffNotPossibleError: The campaign is not in the approval flow.
        ApprovalNotRequestableError: No lead is Ready, so nothing could be requested.
    """
    campaign = _lock_campaign(db, actor, campaign_id)
    require_owner(actor, campaign.owner_id)
    if campaign.status not in APPROVAL_FLOW_STATUSES:
        raise SignOffNotPossibleError
    sequence_ids = _campaign_sequence_ids(db, campaign.id)
    changed = 0
    action_id = uuid.uuid4()
    for sequence_id in sequence_ids:
        ctx = _load(db, actor, sequence_id, lock=True)
        if ctx.sequence.status is not SequenceStatus.READY:
            continue  # same rule as the per-lead request: only a Ready lead can be asked about
        _mark_requested(
            db, ctx, actor, ApprovalRequestScope.CAMPAIGN, ip_address, action_id=action_id
        )
        changed += 1
    if changed == 0:
        raise ApprovalNotRequestableError
    refresh_campaign_status(db, campaign)
    if commit:
        db.commit()
    else:
        db.flush()
    return ApprovalBatch(campaign, changed, len(sequence_ids) - changed)


def request_approval(
    db: Session,
    actor: User,
    sequence_id: uuid.UUID,
    *,
    ip_address: str | None = None,
    commit: bool = True,
    note: str | None = None,
) -> Campaign:
    """The owning rep asks the admin to approve one lead's emails (T-224). Asking twice is a no-op.

    Only this lead changes: it becomes Waiting for Approval and the campaign shows the same
    status while any lead waits. Needs a Ready lead; one that is generating, needs attention or
    was dropped must be fixed first, and an approved lead needs an edit before a new request.

    Args:
        commit: False when the caller adds more rows (the admin alert) and commits itself.
        note: Optional message for the admin, already trimmed and None when empty (T-247).

    Returns:
        The lead's campaign (the caller alerts the admins with it).

    Raises:
        SequenceNotFoundError: No such sequence, or it is another rep's.
        PermissionDeniedError: Only the owner may request (admins may not).
        SignOffNotPossibleError: The campaign is not in the approval flow.
        ApprovalNotRequestableError: The lead is approved or not Ready.
    """
    ctx = _load(db, actor, sequence_id, lock=True)
    require_owner(actor, ctx.campaign.owner_id)
    _require_in_approval_flow(ctx)
    if ctx.sequence.status is SequenceStatus.WAITING_FOR_APPROVAL:
        return ctx.campaign
    if ctx.sequence.status is not SequenceStatus.READY:
        raise ApprovalNotRequestableError
    _mark_requested(
        db, ctx, actor, ApprovalRequestScope.LEAD, ip_address, note, action_id=uuid.uuid4()
    )
    refresh_campaign_status(db, ctx.campaign)
    if commit:
        db.commit()
    else:
        db.flush()
    return ctx.campaign


def approve_sequence(
    db: Session,
    actor: User,
    sequence_id: uuid.UUID,
    engine: DraftingEngine,
    *,
    ip_address: str | None = None,
) -> SequenceDetail:
    """Admin approval of one lead: its emails are re-checked and the rep may send to it (T-224).

    A rep's lead needs an open request first. A lead of a campaign owned by an admin
    has no request step, so an admin may approve a Ready one directly; the audit event records
    `self_approved` when the admin owns the campaign. The re-check at approval time (D-091) can
    fail a draft, for example when the lead opted out since drafting: the lead is then not
    approved, goes to Needs attention and the request closes with a note for the rep. The audit
    event lists the attachment names and hashes that were approved (T-218). Other leads and their
    requests are untouched; the campaign returns to Approved when none is left waiting.

    Raises:
        SequenceNotFoundError: No such sequence.
        PermissionDeniedError: Only an admin may approve (not the rep).
        SignOffNotPossibleError: The campaign is not in the approval flow.
        ApprovalNotRequestedError: A rep's lead has no open request, or the lead is not Ready.
        ApprovalBlockedError: The re-check failed a draft (the results are saved).
    """
    ctx = _load(db, actor, sequence_id, lock=True)
    if actor.role is not UserRole.ADMIN:
        raise PermissionDeniedError
    _require_in_approval_flow(ctx)
    status = ctx.sequence.status
    rep_owned = ctx.owner.role is UserRole.REP
    direct_ok = not rep_owned and status is SequenceStatus.READY
    if status is not SequenceStatus.WAITING_FOR_APPROVAL and not direct_ok:
        raise ApprovalNotRequestedError
    approved = _approve_loaded(
        db,
        actor,
        ctx,
        engine,
        ip_address,
        scope=ApprovalRequestScope.LEAD,
        action_id=uuid.uuid4(),
    )
    db.commit()  # also keeps the fresh check results when the approval is refused
    if not approved:
        raise ApprovalBlockedError
    return _detail(db, ctx)


def _approve_loaded(
    db: Session,
    actor: User,
    ctx: _Context,
    engine: DraftingEngine,
    ip_address: str | None,
    *,
    scope: ApprovalRequestScope,
    action_id: uuid.UUID,
) -> bool:
    """Re-check one lead's drafts and approve it, or send it to Needs attention (no commit).

    Shared by the per-lead approve and approve-all so both apply the same rule (D-091) and write
    the same audit event. The caller has already checked the permission, the approval flow and
    that the lead may be approved, and commits.

    Returns:
        True when the lead was approved, False when a draft failed the final check.
    """
    drafts = _drafts(db, ctx.sequence)
    # Earlier Ignore decisions survive the final re-check for checks that still fail (T-347).
    statuses = [_validate_draft(db, engine, ctx, draft, keep_ignores=True) for draft in drafts]
    if DraftValidationStatus.FAILED in statuses:
        ctx.sequence.status = SequenceStatus.NEEDS_ATTENTION
        ctx.sequence.approval_requested_at = None
        ctx.sequence.approval_request_scope = None
        ctx.sequence.approval_request_note = None
        ctx.sequence.approval_feedback = "An email failed the final check and needs attention."
        refresh_campaign_status(db, ctx.campaign)
        return False
    ctx.sequence.status = SequenceStatus.APPROVED
    ctx.sequence.approval_requested_at = None
    ctx.sequence.approval_request_scope = None
    ctx.sequence.approval_request_note = None
    ctx.sequence.approval_feedback = None
    refresh_campaign_status(db, ctx.campaign)
    record(
        db,
        action=AuditAction.SEQUENCE_APPROVED,
        actor_user_id=actor.id,
        object_type="email_sequence",
        object_id=str(ctx.sequence.id),
        # The approved file list (name and hash), so the audit log shows exactly what was approved.
        summary={
            # T-669: how it was approved, and one id per click, for the activity log.
            "scope": scope.value,
            "action_id": str(action_id),
            "self_approved": actor.id == ctx.campaign.owner_id,
            "attachments": [
                {"filename": item.filename, "sha256": item.sha256}
                for item in attachments_for_step(db, ctx.campaign.id, 1)
            ],
        },
        ip_address=ip_address,
    )
    return True


def approve_all(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    engine: DraftingEngine,
    *,
    ip_address: str | None = None,
) -> ApprovalBatch:
    """Admin approval of every lead of the campaign that is waiting for approval (T-235).

    Each waiting lead goes through the same final re-check and audit event as the per-lead approve
    (D-091), all in one transaction. A lead whose re-check fails is not approved: it goes to Needs
    attention with a note for the rep and is counted as skipped, exactly as in the per-lead
    approve; the other leads are still approved. The campaign becomes Approved when no lead is
    left waiting and at least one is approved.

    Raises:
        CampaignNotFoundError: No such campaign.
        PermissionDeniedError: Only an admin may approve (not the rep).
        SignOffNotPossibleError: The campaign is not in the approval flow.
        ApprovalNotRequestedError: No lead of the campaign is waiting for approval.
    """
    campaign = _lock_campaign(db, actor, campaign_id)
    if actor.role is not UserRole.ADMIN:
        raise PermissionDeniedError
    if campaign.status not in APPROVAL_FLOW_STATUSES:
        raise SignOffNotPossibleError
    waiting_ids = _campaign_sequence_ids(db, campaign.id, SequenceStatus.WAITING_FOR_APPROVAL)
    if not waiting_ids:
        raise ApprovalNotRequestedError
    approved = 0
    action_id = uuid.uuid4()
    for sequence_id in waiting_ids:
        ctx = _load(db, actor, sequence_id, lock=True)
        if _approve_loaded(
            db,
            actor,
            ctx,
            engine,
            ip_address,
            scope=ApprovalRequestScope.CAMPAIGN,
            action_id=action_id,
        ):
            approved += 1
    refresh_campaign_status(db, campaign)
    db.commit()
    return ApprovalBatch(campaign, approved, len(waiting_ids) - approved)


def send_back_sequence(
    db: Session,
    actor: User,
    sequence_id: uuid.UUID,
    feedback: str,
    *,
    ip_address: str | None = None,
) -> SequenceDetail:
    """Admin rejects one lead's request: it goes back to the rep with the feedback (T-224).

    The lead returns to Ready with the feedback attached; the rep edits and requests again. The
    feedback text lives on the sequence; the audit event records only its length.

    Raises:
        SequenceNotFoundError: No such sequence.
        PermissionDeniedError: Only an admin may send a lead back.
        SignOffNotPossibleError: The campaign is not in the approval flow.
        ApprovalNotRequestedError: The lead has no open request to answer.
    """
    ctx = _load(db, actor, sequence_id, lock=True)
    if actor.role is not UserRole.ADMIN:
        raise PermissionDeniedError
    _require_in_approval_flow(ctx)
    if ctx.sequence.status is not SequenceStatus.WAITING_FOR_APPROVAL:
        raise ApprovalNotRequestedError
    ctx.sequence.status = SequenceStatus.READY
    ctx.sequence.approval_requested_at = None
    ctx.sequence.approval_request_scope = None
    ctx.sequence.approval_request_note = None
    ctx.sequence.approval_feedback = feedback
    refresh_campaign_status(db, ctx.campaign)
    record(
        db,
        action=AuditAction.SEQUENCE_CHANGES_REQUESTED,
        actor_user_id=actor.id,
        object_type="email_sequence",
        object_id=str(ctx.sequence.id),
        # T-537: the reviewer's feedback text is shown on the campaign activity timeline.
        summary={"feedback_length": len(feedback), "feedback": feedback},
        ip_address=ip_address,
    )
    db.commit()
    return _detail(db, ctx)


# --------------------------------------------------------------------------- actions


def edit_email(
    db: Session,
    actor: User,
    sequence_id: uuid.UUID,
    step: int,
    ai_sections: dict[str, str],
    engine: DraftingEngine,
    *,
    ip_address: str | None = None,
) -> SequenceDetail:
    """Change the AI sections of one email; the engine rebuilds the text and the checks re-run.

    The request carries AI sections only. The final text always comes from the engine's
    composer (`render_email`), which refuses a fixed or unknown section, so a crafted request
    cannot alter a fixed part. The earlier text of every changed section is kept in the draft's
    edit history. Commits on success.

    Args:
        db: Open session.
        actor: The campaign's owner.
        sequence_id: The sequence being edited.
        step: 1 for the first email, 2 and 3 for the follow-ups.
        ai_sections: The sections to change, by name; others keep their text.
        engine: The drafting engine (the real one via wiring, a fake in tests).
        ip_address: Client address for the audit event, if known.

    Raises:
        SequenceNotFoundError: No such sequence, or it is another rep's.
        PermissionDeniedError: An admin may not edit (an admin may, T-206).
        SequenceNotReviewableError: The sequence is generating, approved or rejected.
        DraftNotFoundError: The sequence has no draft for that step.
        SectionNotEditableError: A section is fixed or unknown for that email.
    """
    ctx = _load(db, actor, sequence_id, lock=True)
    _require_reviewable(ctx, actor, admin_may_edit=True, allow_approved=True)
    _apply_edit(db, actor, ctx, step, ai_sections, engine, sync_status=True, ip_address=ip_address)
    db.commit()
    return _detail(db, ctx)


def set_check_ignored(
    db: Session,
    actor: User,
    sequence_id: uuid.UUID,
    step: int,
    check: ValidatorCheck,
    ignored: bool,
    *,
    ip_address: str | None = None,
) -> SequenceDetail:
    """Ignore or restore one failed check of one email, then re-evaluate the sequence (T-347).

    An ignored check stops blocking approval, so a sequence whose only failures were ignored goes
    back to Ready. It keeps an `ignored_count` so the campaign list still flags it. Restoring
    puts the failure back. The owner rep or an admin may do it, like an edit. Commits.

    Raises:
        SequenceNotFoundError: No such sequence, or it is another rep's.
        PermissionDeniedError: An admin, or a rep who does not own the campaign.
        SequenceNotReviewableError: The sequence is generating, approved or rejected.
        DraftNotFoundError: The sequence has no draft for that step.
        CheckNotIgnorableError: Ignoring a hard-blocking check (1 or 9) or one that passed.
    """
    ctx = _load(db, actor, sequence_id, lock=True)
    _require_reviewable(ctx, actor, admin_may_edit=True)
    _toggle_check_ignored(db, actor, ctx, step, check, ignored, ip_address)
    _sync_status(ctx.sequence, _drafts(db, ctx.sequence))
    refresh_campaign_status(db, ctx.campaign)
    db.commit()
    return _detail(db, ctx)


def set_unsent_check_ignored(
    db: Session,
    actor: User,
    sequence_id: uuid.UUID,
    step: int,
    check: ValidatorCheck,
    ignored: bool,
    *,
    ip_address: str | None = None,
) -> None:
    """Ignore or restore one check of an unsent email of an approved sequence (campaign monitor).

    Same rule as `set_check_ignored`, but the sequence stays approved and nothing is committed:
    outreach.campaign_changes checks that the message is held and commits. Ignoring does not
    change the text, so the campaign needs no new admin approval (T-352).

    Raises:
        SequenceNotFoundError: No such sequence, or it is another rep's.
        PermissionDeniedError: Neither the campaign's owner nor an admin.
        DraftNotFoundError: The sequence has no draft for that step.
        CheckNotIgnorableError: Ignoring a hard-blocking check (1 or 9) or one that passed.
    """
    ctx = _load(db, actor, sequence_id, lock=True)
    _require_owner_or_admin(actor, ctx)
    _toggle_check_ignored(db, actor, ctx, step, check, ignored, ip_address)


def _toggle_check_ignored(
    db: Session,
    actor: User,
    ctx: _Context,
    step: int,
    check: ValidatorCheck,
    ignored: bool,
    ip_address: str | None,
) -> None:
    """Mark or unmark one stored check result as ignored, refresh the draft status and audit it.

    Raises:
        DraftNotFoundError: The sequence has no draft for that step.
        CheckNotIgnorableError: Ignoring a hard-blocking check (1 or 9) or one that passed.
    """
    draft = _draft_for(db, ctx.sequence, step)
    results = list(
        db.scalars(select(ValidationResult).where(ValidationResult.draft_id == draft.id))
    )
    target = next((r for r in results if r.check_id is check), None)
    if target is None:
        raise CheckNotIgnorableError
    if ignored:
        if not _can_ignore(target.check_id, target.status):
            raise CheckNotIgnorableError
        target.ignored_at = now()
        target.ignored_by_user_id = actor.id
    else:
        target.ignored_at = None
        target.ignored_by_user_id = None
    draft.validation_status = _draft_status_of(results)
    record(
        db,
        action=AuditAction.CHECK_IGNORED if ignored else AuditAction.CHECK_RESTORED,
        actor_user_id=actor.id,
        object_type="email_sequence",
        object_id=str(ctx.sequence.id),
        summary={"step": step, "check": check.value},
        ip_address=ip_address,
    )


def edit_unsent_step(
    db: Session,
    actor: User,
    sequence_id: uuid.UUID,
    step: int,
    ai_sections: dict[str, str],
    engine: DraftingEngine,
    *,
    ip_address: str | None = None,
) -> bool:
    """Edit one email of an approved sequence that is not sent yet (campaign monitor).

    Same rebuild and re-validation as `edit_email`, but the sequence status and the draft
    sign-off are left alone and nothing is committed: outreach.campaign_changes checks that the
    message is held, flags the campaign for admin approval and commits everything in one
    transaction. Returns True when the text changed.

    Raises:
        SequenceNotFoundError: No such sequence, or it is another rep's.
        PermissionDeniedError: Neither the campaign's owner nor an admin.
        DraftNotFoundError: The sequence has no draft for that step.
        SectionNotEditableError: A section is fixed or unknown for that email.
    """
    ctx = _load(db, actor, sequence_id, lock=True)
    _require_owner_or_admin(actor, ctx)
    return _apply_edit(
        db, actor, ctx, step, ai_sections, engine, sync_status=False, ip_address=ip_address
    )


def revalidate_unsent_draft(
    db: Session, actor: User, draft_id: uuid.UUID, engine: DraftingEngine
) -> DraftValidationStatus:
    """Re-run the nine checks on an edited, unsent draft before an admin approves it (T-253).

    Earlier Ignore decisions are kept for checks that still fail (T-347). Nothing is committed:
    the caller decides, in its own transaction, whether the approval goes ahead.

    Raises:
        DraftNotFoundError: No such draft.
        SequenceNotFoundError: The draft's sequence is not visible to the actor.
    """
    draft = db.get(EmailDraft, draft_id)
    if draft is None:
        raise DraftNotFoundError
    ctx = _load(db, actor, draft.sequence_id, lock=True)
    return _validate_draft(db, engine, ctx, draft, keep_ignores=True)


def _apply_edit(
    db: Session,
    actor: User,
    ctx: _Context,
    step: int,
    ai_sections: dict[str, str],
    engine: DraftingEngine,
    *,
    sync_status: bool,
    ip_address: str | None,
) -> bool:
    """Rebuild one email from changed AI sections, re-run its checks and audit it (no commit).

    `sync_status` is False for an unsent email of an already approved sequence (edited from the
    campaign monitor): the sequence stays approved and the campaign's admin approval is the gate.
    Returns True when the text really changed.

    Raises:
        DraftNotFoundError: The sequence has no draft for that step.
        SectionNotEditableError: A section is fixed or unknown for that email.
    """
    draft = _draft_for(db, ctx.sequence, step)
    previous = {str(k): str(v) for k, v in dict(draft.ai_sections).items()}
    try:
        rendered = engine.render_email(
            db,
            step,
            {**previous, **ai_sections},
            build_lead_facts(ctx.person, ctx.company),
            build_rep_signature(ctx.owner, read_company_profile(db)),
        )
    except ValueError as error:
        raise SectionNotEditableError from error
    changed = sorted(
        name for name, text in rendered.ai_sections.items() if previous.get(name) != text
    )
    if not changed:  # nothing differs after trimming: no write, no history, no audit
        return False

    draft.ai_sections = dict(rendered.ai_sections)
    draft.subject = rendered.subject or None
    draft.body = rendered.body
    draft.edit_history = [
        *draft.edit_history,  # type: ignore[misc]  # JSONB list of earlier entries
        {
            "kind": "edited",
            "at": now().isoformat(),
            "by": str(actor.id),
            "previous": {name: previous.get(name, "") for name in changed},
        },
    ]
    status = _store_outcomes(db, engine, ctx, draft, rendered)
    if sync_status:
        # New text: this lead's approval is gone and the rep must request it again (T-224).
        clear_lead_approval(db, ctx.sequence, ctx.campaign, actor, ip_address)
        _sync_status(ctx.sequence, _drafts(db, ctx.sequence))
        refresh_campaign_status(db, ctx.campaign)  # a failed check may have closed a request
    record(
        db,
        action=AuditAction.SEQUENCE_EDITED,
        actor_user_id=actor.id,
        object_type="email_sequence",
        object_id=str(ctx.sequence.id),
        summary={"step": step, "sections_changed": len(changed), "validation_status": status.value},
        ip_address=ip_address,
    )
    return True


def reject_sequence(
    db: Session, actor: User, sequence_id: uuid.UUID, *, ip_address: str | None = None
) -> SequenceDetail:
    """Reject a sequence that is Ready or Needs attention; nothing will be sent for that lead.

    Raises:
        SequenceNotFoundError: No such sequence, or it is another rep's.
        PermissionDeniedError: An admin may not reject.
        SequenceNotReviewableError: The sequence is generating, approved or rejected.
    """
    ctx = _load(db, actor, sequence_id, lock=True)
    _require_reviewable(ctx, actor)
    ctx.sequence.status = SequenceStatus.REJECTED
    ctx.sequence.approval_requested_at = None
    ctx.sequence.approval_request_scope = None  # a cancelled lead has no open request
    ctx.sequence.approval_request_note = None
    record(
        db,
        action=AuditAction.SEQUENCE_REJECTED,
        actor_user_id=actor.id,
        object_type="email_sequence",
        object_id=str(ctx.sequence.id),
        ip_address=ip_address,
    )
    db.commit()
    return _detail(db, ctx)


def undo_rejection(
    db: Session, actor: User, sequence_id: uuid.UUID, *, ip_address: str | None = None
) -> SequenceDetail:
    """Take a cancel back: the sequence returns to Ready or Needs attention for review (T-351).

    The status is recomputed from the drafts' stored checks, so a lead cancelled with a failed
    check comes back as Needs attention. Allowed only before the campaign starts sending, because
    a started campaign has already queued its approved leads. The campaign status is refreshed
    from its leads (a campaign that the cancel had completed reopens for review).

    Raises:
        SequenceNotFoundError: No such sequence, or it is another rep's.
        PermissionDeniedError: Only the owning rep may undo (an admin may not).
        NotRejectedError: The sequence is not cancelled.
        UndoAfterStartError: The campaign is running, paused or completed.
    """
    ctx = _load(db, actor, sequence_id, lock=True)
    require_owner(actor, ctx.campaign.owner_id)
    if ctx.sequence.status is not SequenceStatus.REJECTED:
        raise NotRejectedError
    if ctx.campaign.status in STARTED_CAMPAIGN_STATUSES:
        raise UndoAfterStartError
    ctx.sequence.status = SequenceStatus.READY
    _sync_status(ctx.sequence, _drafts(db, ctx.sequence))  # a failed check makes it Needs attention
    refresh_campaign_status(db, ctx.campaign)
    record(
        db,
        action=AuditAction.SEQUENCE_REJECTION_UNDONE,
        actor_user_id=actor.id,
        object_type="email_sequence",
        object_id=str(ctx.sequence.id),
        ip_address=ip_address,
    )
    db.commit()
    return _detail(db, ctx)


def regenerate_sequence(
    db: Session,
    actor: User,
    sequence_id: uuid.UUID,
    feedback: str | None,
    queue: RegenerateQueue,
    *,
    ip_address: str | None = None,
) -> SequenceDetail:
    """Write the sequence again: keep today's text in the history and queue a new draft job.

    The sequence and its campaign go back to "generating"; the draft job (campaigns.drafting)
    replaces the drafts, carries the edit history over and returns the campaign to awaiting
    review when it is done. The jobs are queued after the commit, so a worker never meets a
    state that is not saved; if queueing fails the sequence stays "generating" and the owner can
    use the campaign's retry (which re-queues without the feedback).

    Raises:
        SequenceNotFoundError: No such sequence, or it is another rep's.
        PermissionDeniedError: An admin may not regenerate (an admin may, T-206).
        SequenceNotReviewableError: The sequence is generating, approved or rejected.
    """
    ctx = _load(db, actor, sequence_id, lock=True)
    _require_reviewable(ctx, actor, admin_may_edit=True, allow_approved=True)
    stamp = now().isoformat()
    for draft in _drafts(db, ctx.sequence):
        draft.edit_history = [
            *draft.edit_history,  # type: ignore[misc]  # JSONB list of earlier entries
            {
                "kind": "regenerated",
                "at": stamp,
                "by": str(actor.id),
                "previous": {
                    "subject": draft.subject,
                    "ai_sections": dict(draft.ai_sections),  # type: ignore[call-overload]
                    "body": draft.body,
                },
            },
        ]
    clear_lead_approval(db, ctx.sequence, ctx.campaign, actor, ip_address)
    ctx.sequence.status = SequenceStatus.GENERATING
    ctx.campaign.status = CampaignStatus.GENERATING
    record(
        db,
        action=AuditAction.SEQUENCE_REGENERATED,
        actor_user_id=actor.id,
        object_type="email_sequence",
        object_id=str(ctx.sequence.id),
        summary={"has_feedback": bool(feedback)},
        ip_address=ip_address,
    )
    db.commit()
    queue([ctx.sequence.id], feedback or None)
    return _detail(db, ctx)


def assist_email(
    db: Session,
    actor: User,
    sequence_id: uuid.UUID,
    step: int,
    body: EmailAiAssistRequest,
    engine: DraftingEngine,
) -> EmailAiAssistResponse:
    """Suggest AI edits for selected fields of one email without modifying other steps or saving.

    Raises:
        SequenceNotFoundError: No such sequence, or it belongs to another rep.
        PermissionDeniedError: An admin may not edit (an admin may, T-206).
        SequenceNotReviewableError: The sequence is generating, approved or rejected.
        DraftNotFoundError: The sequence has no draft for that step.
        SectionNotEditableError: Any target or current section is fixed or unknown for this email.
    """
    ctx = _load(db, actor, sequence_id)
    _require_reviewable(ctx, actor, admin_may_edit=True, allow_approved=True)
    return _assist(db, ctx, step, body, engine)


def assist_unsent_email(
    db: Session,
    actor: User,
    sequence_id: uuid.UUID,
    step: int,
    body: EmailAiAssistRequest,
    engine: DraftingEngine,
) -> EmailAiAssistResponse:
    """`assist_email` for an unsent email of an approved sequence (campaign monitor); saves nothing.

    Raises:
        SequenceNotFoundError: No such sequence, or it belongs to another rep.
        PermissionDeniedError: Neither the campaign's owner nor an admin.
        DraftNotFoundError: The sequence has no draft for that step.
        SectionNotEditableError: Any target or current section is fixed or unknown.
    """
    ctx = _load(db, actor, sequence_id)
    _require_owner_or_admin(actor, ctx)
    return _assist(db, ctx, step, body, engine)


def _assist(
    db: Session, ctx: _Context, step: int, body: EmailAiAssistRequest, engine: DraftingEngine
) -> EmailAiAssistResponse:
    """The assistant call both entry points share; the caller already checked permission."""
    draft = _draft_for(db, ctx.sequence, step)
    saved_sections = {str(k): str(v) for k, v in dict(draft.ai_sections).items()}
    allowed = set(saved_sections)
    if any(name not in allowed for name in body.target_fields):
        raise SectionNotEditableError
    if any(name not in allowed for name in body.current_sections):
        raise SectionNotEditableError
    merged_sections = {**saved_sections, **body.current_sections}
    try:
        result = engine.assist_email(
            db,
            EmailAssistRequest(
                step=step,
                lead=build_lead_facts(ctx.person, ctx.company),
                instruction=body.instruction,
                target_fields=tuple(body.target_fields),
                current_sections=merged_sections,
                complex_reply=body.complex_reply,
                history=tuple(
                    EmailAssistTurn(role=turn.role, content=turn.content) for turn in body.history
                ),
            ),
        )
    except ValueError as error:
        raise SectionNotEditableError from error
    return EmailAiAssistResponse(
        reply=result.reply,
        suggested_sections=result.suggested_sections,
    )


__all__ = [
    "ApprovalBlockedError",
    "ApprovalNotRequestableError",
    "ApprovalNotRequestedError",
    "CheckNotIgnorableError",
    "DraftNotFoundError",
    "NotRejectedError",
    "RegenerateQueue",
    "SectionNotEditableError",
    "SequenceNotFoundError",
    "SequenceNotReviewableError",
    "SignOffNotPossibleError",
    "UndoAfterStartError",
    "approve_sequence",
    "assist_email",
    "assist_unsent_email",
    "edit_email",
    "edit_unsent_step",
    "get_sequence",
    "list_sequences",
    "reject_sequence",
    "regenerate_sequence",
    "request_approval",
    "send_back_sequence",
    "set_check_ignored",
    "set_unsent_check_ignored",
    "undo_rejection",
]
