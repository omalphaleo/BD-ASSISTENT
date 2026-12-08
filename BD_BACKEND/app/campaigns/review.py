"""Review of drafted sequences: view, edit, regenerate, approve, reject, undo, bulk approve (M4-B4).

Needed because the rep is the human gate between AI drafts and anything that could ever be sent
(D-090, D-091). Every rule lives here and is re-checked on each call: the owner alone changes a
sequence (a manager or admin only reads), an edit carries AI sections only and the final text is
always rebuilt by the drafting engine's composer (never concatenated here), every edit is
re-validated, and a failed check blocks approval. The engine is reached only through the
contract (`DraftingEngine`); the routes in review_api.py are thin wrappers. In M4 "approved" is
the end of the line for this module: nothing is queued or sent here. M5 plans and sends from
the outreach module, and an undo is refused once the campaign has started (M5-A4).
"""

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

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
    ApproveReadyResponse,
    BulkApproveResponse,
    BulkSkip,
    BulkSkipReason,
    CheckResultResponse,
    EmailAiAssistRequest,
    EmailAiAssistResponse,
    EmailDetail,
    GuidanceResponse,
    SequenceDetail,
    SequenceListResponse,
    SequenceSummary,
)
from app.campaigns.services import CampaignNotFoundError, can_view_campaign, ignored_check_counts
from app.campaigns.signoff import clear_signoff
from app.compliance.contracts import EligibilityReason
from app.core.clock import now
from app.core.models import User, UserRole
from app.core.permissions import PermissionDeniedError, is_owner, require_owner
from app.core.visibility import viewable_owner_ids
from app.leads.models import Company, Person, PersonEmail

# Queues the draft job again with the rep's feedback (campaigns.tasks.queue_draft_sequences).
RegenerateQueue = Callable[[Sequence[uuid.UUID], str | None], int]

# A sequence the rep can still work on: edit, regenerate, approve or reject.
REVIEWABLE = (SequenceStatus.READY, SequenceStatus.NEEDS_ATTENTION)
# Sequences that still need a decision; the campaign is approved when none is left (D-090).
UNDECIDED = (SequenceStatus.GENERATING, *REVIEWABLE)
CHECK_ORDER = {check: index for index, check in enumerate(ValidatorCheck)}
# Checks 1 and 9 can never be ignored: a draft missing its fixed parts, or a lead who opted out or
# is no longer eligible, must not be sent (T-347, D-066, D-091).
HARD_BLOCK_CHECKS = frozenset(
    {ValidatorCheck.REQUIRED_SECTIONS, ValidatorCheck.OPT_OUT_AND_ELIGIBILITY}
)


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


class NotApprovedError(Exception):
    """Undo was asked for a sequence that is not approved."""


class UndoAfterStartError(Exception):
    """Undo was asked after the campaign started sending (running, paused or completed)."""


class DraftsNotSignedOffError(Exception):
    """A rep tried to approve before the admin signed off the campaign's drafts (T-211)."""


class SignOffNotPossibleError(Exception):
    """The campaign is not awaiting review, so there is nothing for the admin to sign off."""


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
) -> SequenceSummary:
    """The queue row of a sequence, with its warning and failure counts.

    Args:
        ctx: The sequence with its campaign, lead and owner.
        drafts: The sequence's drafts, for the counts.
        lead_email: The lead's address; only the detail view looks it up.
        ignored_count: How many checks a reviewer ignored instead of fixing (T-347).
    """
    statuses = [draft.validation_status for draft in drafts]
    return SequenceSummary(
        id=ctx.sequence.id,
        campaign_id=ctx.campaign.id,
        campaign_name=ctx.campaign.name,
        status=ctx.sequence.status,
        lead_name=f"{ctx.person.first_name} {ctx.person.last_name or ''}".strip(),
        lead_id=ctx.person.id,
        lead_title=ctx.person.title,
        lead_email=lead_email,
        ignored_count=ignored_count,
        company_name=ctx.company.name if ctx.company else None,
        warning_count=statuses.count(DraftValidationStatus.WARNING),
        failure_count=statuses.count(DraftValidationStatus.FAILED),
        updated_at=ctx.sequence.updated_at,
        drafts_approved=ctx.campaign.drafts_approved_at is not None,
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
        ),
        emails=emails,
        guidance=GuidanceResponse(
            voice_tone=guidance.get("voice_tone"),
            size_profile=guidance.get("size_profile"),
            industry_profile=guidance.get("industry_profile"),
        )
        if isinstance(guidance, dict)
        else None,
    )


def get_sequence(db: Session, actor: User, sequence_id: uuid.UUID) -> SequenceDetail:
    """Return one sequence for review (the owner, or read-only for a manager or admin).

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
    """One page of the review queue: a rep's own sequences, or all of them for a manager or admin.

    Args:
        db: Open session.
        actor: The signed-in user.
        campaign_id: Only this campaign's sequences, or None for all.
        status: Only sequences in this status, or None for all.
        limit: Page size.
        offset: Rows to skip.
    """
    conditions = []
    if actor.role not in (UserRole.MANAGER, UserRole.ADMIN):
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
    items = [
        _summary(
            _Context(sequence, campaign, person, company, actor),
            drafts_by_sequence.get(sequence.id, []),
            ignored_count=ignored_counts.get(sequence.id, 0),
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
    """Ready when no draft failed, otherwise needs attention (a failed check blocks approval)."""
    failed = any(d.validation_status is DraftValidationStatus.FAILED for d in drafts)
    sequence.status = SequenceStatus.NEEDS_ATTENTION if failed else SequenceStatus.READY


def _finish_campaign_if_decided(db: Session, campaign: Campaign) -> None:
    """Move the campaign to approved once every sequence is approved or rejected (D-090).

    A campaign whose sequences were all rejected stays in review: nothing was approved.
    """
    if campaign.status is not CampaignStatus.AWAITING_REVIEW:
        return
    counts = dict(
        db.execute(
            select(EmailSequence.status, func.count())
            .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
            .where(CampaignLead.campaign_id == campaign.id)
            .group_by(EmailSequence.status)
        ).all()
    )
    if any(counts.get(status, 0) for status in UNDECIDED):
        return
    if counts.get(SequenceStatus.APPROVED, 0):
        campaign.status = CampaignStatus.APPROVED


def _require_reviewable(ctx: _Context, actor: User, *, admin_may_edit: bool = False) -> None:
    """The actor must own the campaign and the sequence must still be open for review.

    Args:
        ctx: The loaded sequence.
        actor: The signed-in user.
        admin_may_edit: True for edit-type actions (edit, AI assist, regenerate), which an admin
            may also do on any rep's sequence (T-206). Approve, reject and undo stay owner-only.

    Raises:
        PermissionDeniedError: A manager, an admin on an owner-only action, or another user.
        SequenceNotReviewableError: The sequence is generating, approved or rejected.
    """
    if not (admin_may_edit and actor.role is UserRole.ADMIN):
        require_owner(actor, ctx.campaign.owner_id)
    if ctx.sequence.status not in REVIEWABLE:
        raise SequenceNotReviewableError


def _require_owner_or_admin(actor: User, ctx: _Context) -> None:
    """Monitor edits of a held email: the owner rep or any admin (T-337).

    Raises:
        PermissionDeniedError: a manager, or a rep who does not own the campaign.
    """
    if actor.role is not UserRole.ADMIN:
        require_owner(actor, ctx.campaign.owner_id)


def _require_signed_off(campaign: Campaign) -> None:
    """The admin must have signed off the drafts before a rep may approve anything (T-211).

    Raises:
        DraftsNotSignedOffError: The campaign has no admin sign-off.
    """
    if campaign.drafts_approved_at is None:
        raise DraftsNotSignedOffError


def approve_drafts(
    db: Session, actor: User, campaign_id: uuid.UUID, *, ip_address: str | None = None
) -> Campaign:
    """Admin sign-off: the drafts are reviewed, so the owning rep may now approve (T-211).

    Raises:
        CampaignNotFoundError: No such campaign.
        PermissionDeniedError: Only an admin may sign off (not the rep, not a manager).
        SignOffNotPossibleError: The campaign is not awaiting review.
    """
    campaign = db.scalars(
        select(Campaign).where(Campaign.id == campaign_id).with_for_update()
    ).one_or_none()
    if campaign is None or not can_view_campaign(actor, campaign):
        raise CampaignNotFoundError
    if actor.role is not UserRole.ADMIN:
        raise PermissionDeniedError
    if campaign.status is not CampaignStatus.AWAITING_REVIEW:
        raise SignOffNotPossibleError
    campaign.drafts_approved_at = now()
    campaign.drafts_approved_by_id = actor.id
    record(
        db,
        action=AuditAction.CAMPAIGN_DRAFTS_APPROVED,
        actor_user_id=actor.id,
        object_type="campaign",
        object_id=str(campaign.id),
        # The approved file list (name and hash), so the audit log shows exactly what was signed.
        summary={
            "attachments": [
                {"filename": item.filename, "sha256": item.sha256}
                for item in attachments_for_step(db, campaign.id, 1)
            ]
        },
        ip_address=ip_address,
    )
    db.commit()
    return campaign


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
        PermissionDeniedError: A manager may not edit (an admin may, T-206).
        SequenceNotReviewableError: The sequence is generating, approved or rejected.
        DraftNotFoundError: The sequence has no draft for that step.
        SectionNotEditableError: A section is fixed or unknown for that email.
    """
    ctx = _load(db, actor, sequence_id, lock=True)
    _require_reviewable(ctx, actor, admin_may_edit=True)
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
        PermissionDeniedError: A manager, or a rep who does not own the campaign.
        SequenceNotReviewableError: The sequence is generating, approved or rejected.
        DraftNotFoundError: The sequence has no draft for that step.
        CheckNotIgnorableError: Ignoring a hard-blocking check (1 or 9) or one that passed.
    """
    ctx = _load(db, actor, sequence_id, lock=True)
    _require_reviewable(ctx, actor, admin_may_edit=True)
    _toggle_check_ignored(db, actor, ctx, step, check, ignored, ip_address)
    _sync_status(ctx.sequence, _drafts(db, ctx.sequence))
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
            build_rep_signature(ctx.owner),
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
        _sync_status(ctx.sequence, _drafts(db, ctx.sequence))
        clear_signoff(db, ctx.campaign, actor, ip_address)  # new text: the admin must re-approve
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


def _approve(db: Session, engine: DraftingEngine, ctx: _Context) -> DraftValidationStatus:
    """Re-check every draft and approve the sequence when none failed.

    Validation runs again at approval time (D-091), which also re-runs check 9, so a lead who
    opted out since drafting blocks the approval. The new results are stored either way.

    Returns:
        The worst status found. FAILED means nothing was approved and the sequence now needs
        attention; PASSED or WARNING means it is approved.
    """
    drafts = _drafts(db, ctx.sequence)
    statuses = [_validate_draft(db, engine, ctx, draft, keep_ignores=True) for draft in drafts]
    worst = (
        DraftValidationStatus.FAILED
        if DraftValidationStatus.FAILED in statuses
        else DraftValidationStatus.WARNING
        if DraftValidationStatus.WARNING in statuses
        else DraftValidationStatus.PASSED
    )
    if worst is DraftValidationStatus.FAILED:
        ctx.sequence.status = SequenceStatus.NEEDS_ATTENTION
    else:
        ctx.sequence.status = SequenceStatus.APPROVED
        _finish_campaign_if_decided(db, ctx.campaign)
    return worst


def approve_sequence(
    db: Session,
    actor: User,
    sequence_id: uuid.UUID,
    engine: DraftingEngine,
    *,
    ip_address: str | None = None,
) -> SequenceDetail:
    """Approve one sequence after re-checking it; a failed check blocks the approval (D-091).

    Raises:
        SequenceNotFoundError: No such sequence, or it is another rep's.
        PermissionDeniedError: A manager or admin may not approve.
        SequenceNotReviewableError: The sequence is generating, approved or rejected.
        DraftsNotSignedOffError: The admin has not approved the drafts yet (T-211).
        ApprovalBlockedError: It needs attention, or the re-check found a failed check (the
            new results are saved so the screen shows them).
    """
    ctx = _load(db, actor, sequence_id, lock=True)
    _require_reviewable(ctx, actor)
    _require_signed_off(ctx.campaign)
    if ctx.sequence.status is SequenceStatus.NEEDS_ATTENTION:
        raise ApprovalBlockedError
    if _approve(db, engine, ctx) is DraftValidationStatus.FAILED:
        db.commit()  # keep the fresh results and the new status, then refuse
        raise ApprovalBlockedError
    record(
        db,
        action=AuditAction.SEQUENCE_APPROVED,
        actor_user_id=actor.id,
        object_type="email_sequence",
        object_id=str(ctx.sequence.id),
        ip_address=ip_address,
    )
    db.commit()
    return _detail(db, ctx)


def bulk_approve(
    db: Session,
    actor: User,
    sequence_ids: Sequence[uuid.UUID],
    engine: DraftingEngine,
    *,
    ip_address: str | None = None,
) -> BulkApproveResponse:
    """Approve the eligible sequences among those listed; leave every other one for review.

    Only a sequence the actor owns, that is Ready and whose drafts have no failed check, is
    approved, and only if the re-check at approval time has none either. Non-blocking warnings
    do not stop it (T-330, refines D-091 which required a warning-free draft).
    The rep chose the ids after seeing the list; the server still decides which are eligible.
    One audit event holds the counts. Commits once.

    Returns:
        The approved ids and the skipped ones with the reason.
    """
    approved: list[uuid.UUID] = []
    skipped: list[BulkSkip] = []
    for sequence_id in dict.fromkeys(sequence_ids):  # in order, without repeats
        reason = _bulk_approve_one(db, actor, sequence_id, engine)
        if reason is None:
            approved.append(sequence_id)
        else:
            skipped.append(BulkSkip(sequence_id=sequence_id, reason=reason))
    record(
        db,
        action=AuditAction.SEQUENCE_BULK_APPROVED,
        actor_user_id=actor.id,
        object_type="email_sequence",
        summary={"requested": len(approved) + len(skipped), "approved": len(approved)},
        ip_address=ip_address,
    )
    db.commit()
    return BulkApproveResponse(approved=approved, skipped=skipped)


def approve_ready_in_campaign(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    engine: DraftingEngine,
    *,
    ip_address: str | None = None,
) -> ApproveReadyResponse:
    """Approve every Ready sequence of one campaign; everything else is left untouched.

    The server picks the ids itself (status Ready only), so rejected, approved, generating and
    needs-attention sequences are never selected. Each one still goes through `bulk_approve`'s
    rules: no failed check in the drafts or the re-check at approval time (T-330); a sequence
    with a failure stays Ready for one-by-one review.

    Returns:
        The approved and skipped counts, and each skipped id with its reason.

    Raises:
        CampaignNotFoundError: No such campaign, or it is another rep's.
        PermissionDeniedError: A manager or admin can see it but may not approve (read-only).
        DraftsNotSignedOffError: The admin has not approved the drafts yet (T-211).
    """
    campaign = db.get(Campaign, campaign_id)
    if campaign is None or not can_view_campaign(actor, campaign):
        raise CampaignNotFoundError
    require_owner(actor, campaign.owner_id)
    _require_signed_off(campaign)
    ready_ids = db.scalars(
        select(EmailSequence.id)
        .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
        .where(
            CampaignLead.campaign_id == campaign.id,
            EmailSequence.status == SequenceStatus.READY,
        )
        .order_by(EmailSequence.id)
    ).all()
    result = bulk_approve(db, actor, ready_ids, engine, ip_address=ip_address)
    return ApproveReadyResponse(
        approved_count=len(result.approved),
        skipped_count=len(result.skipped),
        skipped=result.skipped,
    )


def _bulk_approve_one(
    db: Session, actor: User, sequence_id: uuid.UUID, engine: DraftingEngine
) -> BulkSkipReason | None:
    """Approve one sequence for a bulk approval; return why it was skipped, or None if approved."""
    try:
        ctx = _load(db, actor, sequence_id, lock=True)
    except SequenceNotFoundError:
        return BulkSkipReason.NOT_FOUND
    # A manager or admin can see the sequence but it is never theirs to approve.
    if not is_owner(actor, ctx.campaign.owner_id):
        return BulkSkipReason.NOT_FOUND
    if ctx.campaign.drafts_approved_at is None:
        return BulkSkipReason.AWAITING_ADMIN_APPROVAL
    if ctx.sequence.status is not SequenceStatus.READY:
        return BulkSkipReason.NOT_READY
    drafts = _drafts(db, ctx.sequence)
    # A non-blocking warning does not stop a bulk approval (T-330, refines D-091); only a failed
    # check does, the same rule as approving the sequence by hand.
    if len(drafts) != len(STEPS) or any(
        d.validation_status is DraftValidationStatus.FAILED for d in drafts
    ):
        return BulkSkipReason.HAS_WARNINGS_OR_FAILURES
    if _approve(db, engine, ctx) is DraftValidationStatus.FAILED:
        # The re-check found a failure: undo the approval, keep the fresh results.
        if ctx.sequence.status is SequenceStatus.APPROVED:
            ctx.sequence.status = SequenceStatus.READY
            ctx.campaign.status = CampaignStatus.AWAITING_REVIEW
        return BulkSkipReason.HAS_WARNINGS_OR_FAILURES
    return None


def reject_sequence(
    db: Session, actor: User, sequence_id: uuid.UUID, *, ip_address: str | None = None
) -> SequenceDetail:
    """Reject a sequence that is Ready or Needs attention; nothing will be sent for that lead.

    Raises:
        SequenceNotFoundError: No such sequence, or it is another rep's.
        PermissionDeniedError: A manager or admin may not reject.
        SequenceNotReviewableError: The sequence is generating, approved or rejected.
    """
    ctx = _load(db, actor, sequence_id, lock=True)
    _require_reviewable(ctx, actor)
    ctx.sequence.status = SequenceStatus.REJECTED
    _finish_campaign_if_decided(db, ctx.campaign)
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
    check comes back as Needs attention. Like undoing an approval, it is allowed only before the
    campaign starts sending, because a started campaign has already queued its approved leads.

    Raises:
        SequenceNotFoundError: No such sequence, or it is another rep's.
        PermissionDeniedError: A manager or admin may not undo.
        NotRejectedError: The sequence is not cancelled.
        UndoAfterStartError: The campaign is running, paused or completed.
    """
    ctx = _load(db, actor, sequence_id, lock=True)
    require_owner(actor, ctx.campaign.owner_id)
    if ctx.sequence.status is not SequenceStatus.REJECTED:
        raise NotRejectedError
    if ctx.campaign.status in STARTED_CAMPAIGN_STATUSES:
        raise UndoAfterStartError
    _sync_status(ctx.sequence, _drafts(db, ctx.sequence))
    # The cancel may have been the last undecided lead and approved the campaign: reopen it.
    if ctx.campaign.status is CampaignStatus.APPROVED:
        ctx.campaign.status = CampaignStatus.AWAITING_REVIEW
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


def undo_approval(
    db: Session, actor: User, sequence_id: uuid.UUID, *, ip_address: str | None = None
) -> SequenceDetail:
    """Take an approval back: the sequence is Ready again and the campaign is open for review.

    Allowed only before the campaign starts sending (M5-A4 decision 2): once it is running,
    paused or completed, messages exist in the outreach queue and `campaigns` may not look at
    them, so the campaign status alone decides. Stricter than "until the first send" on purpose.

    Raises:
        SequenceNotFoundError: No such sequence, or it is another rep's.
        PermissionDeniedError: A manager or admin may not undo.
        NotApprovedError: The sequence is not approved.
        UndoAfterStartError: The campaign is running, paused or completed.
    """
    ctx = _load(db, actor, sequence_id, lock=True)
    require_owner(actor, ctx.campaign.owner_id)
    if ctx.sequence.status is not SequenceStatus.APPROVED:
        raise NotApprovedError
    if ctx.campaign.status in STARTED_CAMPAIGN_STATUSES:
        raise UndoAfterStartError
    ctx.sequence.status = SequenceStatus.READY
    if ctx.campaign.status is CampaignStatus.APPROVED:
        ctx.campaign.status = CampaignStatus.AWAITING_REVIEW
    record(
        db,
        action=AuditAction.SEQUENCE_APPROVAL_UNDONE,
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
        PermissionDeniedError: A manager may not regenerate (an admin may, T-206).
        SequenceNotReviewableError: The sequence is generating, approved or rejected.
    """
    ctx = _load(db, actor, sequence_id, lock=True)
    _require_reviewable(ctx, actor, admin_may_edit=True)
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
    ctx.sequence.status = SequenceStatus.GENERATING
    ctx.campaign.status = CampaignStatus.GENERATING
    clear_signoff(db, ctx.campaign, actor, ip_address)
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
        PermissionDeniedError: A manager may not edit (an admin may, T-206).
        SequenceNotReviewableError: The sequence is generating, approved or rejected.
        DraftNotFoundError: The sequence has no draft for that step.
        SectionNotEditableError: Any target or current section is fixed or unknown for this email.
    """
    ctx = _load(db, actor, sequence_id)
    _require_reviewable(ctx, actor, admin_may_edit=True)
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
    "DraftsNotSignedOffError",
    "SignOffNotPossibleError",
    "approve_drafts",
    "DraftNotFoundError",
    "NotApprovedError",
    "RegenerateQueue",
    "SectionNotEditableError",
    "SequenceNotFoundError",
    "SequenceNotReviewableError",
    "approve_sequence",
    "assist_email",
    "assist_unsent_email",
    "bulk_approve",
    "edit_email",
    "edit_unsent_step",
    "get_sequence",
    "list_sequences",
    "reject_sequence",
    "regenerate_sequence",
    "undo_approval",
]
