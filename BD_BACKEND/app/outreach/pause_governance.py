"""Record and read what changed while a campaign was paused (T-253).

Needed so an admin can approve a paused campaign's edits from facts instead of trust: each pause
opens a session with the rep's mandatory reason, every edited email and removed lead is stored
with a baseline, the latest value and its own mandatory reason, and the review shows only what
changed. campaign_control (pause, resume) and campaign_changes (edit, remove, submit, approve,
reject) call these helpers; they never commit, the caller owns the transaction. This module must
not import campaign_control or campaign_changes (they import it).

Rules:
- Only AI-section text is tracked for an email (fixed sections are server-protected, D-084).
- The baseline is captured once, on the first edit of an email in this pause; later edits update
  the latest value, so the admin sees the net change. Editing back to the baseline drops the row.
- A removed lead replaces the edit rows of its emails (the removal is the net change).
"""

import uuid
from collections.abc import Mapping, Sequence

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.campaigns.drafting import STEPS
from app.campaigns.models import Campaign, EmailDraft
from app.campaigns.pause_models import (
    LIVE_SESSION_STATUSES,
    CampaignPauseChange,
    CampaignPauseSession,
    PauseChangeKind,
    PauseChangeStatus,
    PauseSessionStatus,
)
from app.core.clock import now
from app.core.models import User
from app.leads.models import Company, Person, PersonEmail
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.pause_schemas import (
    PauseChangeItem,
    PauseReviewResponse,
    PauseSessionView,
    SectionDiff,
    UnchangedItem,
)

# Used for a campaign that was paused before sessions existed (migration 0037): the first edit
# opens a session on the spot, and this text says honestly that no reason was collected.
LEGACY_PAUSE_REASON = "Paused before pause reasons were recorded"


class MissingNoteError(Exception):
    """A mandatory note (pause reason, change reason, overall note, feedback) is blank."""


def require_note(text: str | None) -> str:
    """Return the trimmed note.

    Raises:
        MissingNoteError: the note is missing or only whitespace.
    """
    note = (text or "").strip()
    if not note:
        raise MissingNoteError
    return note


def live_session(
    db: Session, campaign_id: uuid.UUID, *, lock: bool = False
) -> CampaignPauseSession | None:
    """The campaign's current session (open, submitted or rejected), or None."""
    stmt = select(CampaignPauseSession).where(
        CampaignPauseSession.campaign_id == campaign_id,
        CampaignPauseSession.status.in_(LIVE_SESSION_STATUSES),
    )
    return db.scalars(stmt.with_for_update() if lock else stmt).one_or_none()


def latest_session(db: Session, campaign_id: uuid.UUID) -> CampaignPauseSession | None:
    """The newest session of any status (the review and the feedback banner read it)."""
    return db.scalars(
        select(CampaignPauseSession)
        .where(CampaignPauseSession.campaign_id == campaign_id)
        .order_by(CampaignPauseSession.paused_at.desc(), CampaignPauseSession.id)
        .limit(1)
    ).first()


def open_session(
    db: Session, campaign: Campaign, actor: User, pause_reason: str
) -> CampaignPauseSession:
    """Start the session of a new pause.

    Raises:
        MissingNoteError: the pause reason is blank.
    """
    session = CampaignPauseSession(
        campaign_id=campaign.id,
        pause_reason=require_note(pause_reason),
        paused_by_id=actor.id,
        paused_at=now(),
    )
    db.add(session)
    db.flush()
    return session


def ensure_session(db: Session, campaign: Campaign, actor: User) -> CampaignPauseSession:
    """The live session, opening a legacy one for a campaign paused before sessions existed."""
    session = live_session(db, campaign.id, lock=True)
    if session is not None:
        return session
    session = CampaignPauseSession(
        campaign_id=campaign.id,
        pause_reason=LEGACY_PAUSE_REASON,
        paused_by_id=actor.id,
        paused_at=now(),
    )
    db.add(session)
    db.flush()
    return session


def reopen_for_edit(session: CampaignPauseSession) -> None:
    """A new edit invalidates a submission or rejection: the session is open again."""
    if session.status is not PauseSessionStatus.OPEN:
        session.status = PauseSessionStatus.OPEN
        session.submitted_by_id = None
        session.submitted_at = None


def change_rows(
    db: Session, session: CampaignPauseSession, *, lock: bool = False
) -> list[CampaignPauseChange]:
    """The session's changed items, oldest first; `lock` takes row locks for a decision."""
    query = (
        select(CampaignPauseChange)
        .where(CampaignPauseChange.session_id == session.id)
        .order_by(CampaignPauseChange.created_at, CampaignPauseChange.id)
    )
    return list(db.scalars(query.with_for_update() if lock else query))


def reset_decision(row: CampaignPauseChange) -> None:
    """Make an item undecided again (it was edited, or the rep resubmits a rejected item)."""
    row.status = PauseChangeStatus.PENDING
    row.admin_feedback = None
    row.reviewed_by_id = None
    row.reviewed_at = None


def count_undecided(db: Session, session: CampaignPauseSession) -> int:
    """How many items of the session still need an admin decision or a fix (not approved)."""
    return len(
        db.scalars(
            select(CampaignPauseChange.id).where(
                CampaignPauseChange.session_id == session.id,
                CampaignPauseChange.status != PauseChangeStatus.APPROVED,
            )
        ).all()
    )


def count_changes(db: Session, session: CampaignPauseSession) -> int:
    """How many changed items the session holds."""
    return len(
        db.scalars(
            select(CampaignPauseChange.id).where(CampaignPauseChange.session_id == session.id)
        ).all()
    )


def lead_label(db: Session, person_id: uuid.UUID) -> str:
    """ "First Last, Company" as it reads now; frozen into the change row."""
    person = db.get(Person, person_id)
    if person is None:  # cannot happen: campaign leads reference people with RESTRICT
        return "Unknown lead"
    name = " ".join(part for part in (person.first_name, person.last_name) if part)
    company = db.get(Company, person.company_id) if person.company_id else None
    return f"{name}, {company.name}" if company else name


def record_email_edit(
    db: Session,
    session: CampaignPauseSession,
    actor: User,
    *,
    draft: EmailDraft,
    person_id: uuid.UUID,
    campaign_lead_id: uuid.UUID,
    baseline_sections: Mapping[str, str],
    current_sections: Mapping[str, str],
    reason: str,
) -> None:
    """Store or update the change row of an edited email, or drop it when back at baseline.

    Args:
        draft: The edited draft (identifies the email and its step).
        baseline_sections: The AI sections as they were just before this edit; used as the
            baseline only when the email has no row yet in this pause.
        reason: The rep's reason for this edit (mandatory).

    Raises:
        MissingNoteError: the reason is blank.
    """
    note = require_note(reason)
    current = dict(current_sections)
    row = db.scalars(
        select(CampaignPauseChange).where(
            CampaignPauseChange.session_id == session.id, CampaignPauseChange.draft_id == draft.id
        )
    ).one_or_none()
    if row is None:
        row = CampaignPauseChange(
            session_id=session.id,
            kind=PauseChangeKind.EMAIL_EDIT,
            draft_id=draft.id,
            campaign_lead_id=campaign_lead_id,
            person_id=person_id,
            lead_label=lead_label(db, person_id),
            step=STEPS.index(draft.step) + 1,
            baseline_json=dict(baseline_sections),
            current_json=current,
            change_reason=note,
            changed_by_id=actor.id,
        )
        db.add(row)
    else:
        row.current_json = current
        row.change_reason = note
        row.changed_by_id = actor.id
        reset_decision(row)  # new text: an earlier approval or rejection no longer applies
    if row.baseline_json == current:  # edited back to what it was: nothing to approve
        db.delete(row)
    db.flush()


def record_lead_removal(
    db: Session,
    session: CampaignPauseSession,
    actor: User,
    *,
    campaign_lead_id: uuid.UUID,
    person_id: uuid.UUID,
    draft_ids: Sequence[uuid.UUID],
    removed_steps: Sequence[int],
    reason: str,
) -> None:
    """Store the removal of a lead; its earlier edit rows go (the removal is the net change).

    Raises:
        MissingNoteError: the reason is blank.
    """
    note = require_note(reason)
    db.execute(
        delete(CampaignPauseChange).where(
            CampaignPauseChange.session_id == session.id,
            CampaignPauseChange.draft_id.in_(list(draft_ids)),
        )
    )
    db.add(
        CampaignPauseChange(
            session_id=session.id,
            kind=PauseChangeKind.LEAD_REMOVED,
            campaign_lead_id=campaign_lead_id,
            person_id=person_id,
            lead_label=lead_label(db, person_id),
            removed_steps=sorted(removed_steps),
            change_reason=note,
            changed_by_id=actor.id,
        )
    )
    db.flush()


def _section_diffs(row: CampaignPauseChange) -> list[SectionDiff]:
    """Only the sections whose text differs from the baseline, in a stable order."""
    before = row.baseline_json or {}
    after = row.current_json or {}
    return [
        SectionDiff(name=name, before=before.get(name, ""), after=after.get(name, ""))
        for name in sorted({*before, *after})
        if before.get(name, "") != after.get(name, "")
    ]


def _email(db: Session, user_id: uuid.UUID | None) -> str | None:
    """A user's email for display, or None when the row is gone."""
    user = db.get(User, user_id) if user_id else None
    return user.email if user else None


def _unchanged_items(
    db: Session, campaign: Campaign, changed_draft_ids: set[uuid.UUID]
) -> list[UnchangedItem]:
    """Held emails nobody edited in this pause (for the 'show unchanged' toggle)."""
    rows = db.execute(
        select(EmailDraft.id, EmailDraft.step, OutreachMessage.person_id)
        .join(OutreachMessage, OutreachMessage.draft_id == EmailDraft.id)
        .where(
            OutreachMessage.campaign_id == campaign.id,
            OutreachMessage.status == OutreachMessageStatus.HELD,
        )
        .order_by(OutreachMessage.planned_for, OutreachMessage.id)
    )
    return [
        UnchangedItem(lead_label=lead_label(db, person_id), step=STEPS.index(step) + 1)
        for draft_id, step, person_id in rows
        if draft_id not in changed_draft_ids
    ]


def _with_approved_history(
    db: Session, campaign: Campaign, session_rows: Sequence[CampaignPauseChange]
) -> list[CampaignPauseChange]:
    """The current session's rows plus every approved row of the campaign's earlier sessions.

    A new pause starts a new session, so without this an approved change would vanish from the
    "Approved changes" tab as soon as someone edits again. Only approved rows are added: pending
    and rejected items stay scoped to the active session. Duplicates (the current session's
    approved rows) are dropped by id; the result is chronological.
    """
    approved_rows = db.scalars(
        select(CampaignPauseChange)
        .join(CampaignPauseSession, CampaignPauseChange.session_id == CampaignPauseSession.id)
        .where(
            CampaignPauseSession.campaign_id == campaign.id,
            CampaignPauseChange.status == PauseChangeStatus.APPROVED,
        )
    ).all()
    merged = {row.id: row for row in [*approved_rows, *session_rows]}
    return sorted(merged.values(), key=lambda row: (row.created_at, row.id))


def build_review(
    db: Session,
    campaign: Campaign,
    session: CampaignPauseSession | None,
    *,
    include_unchanged: bool,
    can_submit: bool,
    can_approve: bool,
    can_reject: bool,
    admin_flow: bool = False,
    can_admin_finalize: bool = False,
    hide_drafts: bool = False,
) -> PauseReviewResponse:
    """Assemble the review: header, changed items only, optionally the untouched emails.

    `hide_drafts` drops every item that is not approved, so a rep's unsubmitted edits stay
    invisible to an admin until the rep submits them.
    """
    changes: list[PauseChangeItem] = []
    unchanged: list[UnchangedItem] = []
    view: PauseSessionView | None = None
    if session is not None:
        rows = db.scalars(
            select(CampaignPauseChange)
            .where(CampaignPauseChange.session_id == session.id)
            .order_by(CampaignPauseChange.created_at, CampaignPauseChange.id)
        ).all()
        if hide_drafts:
            rows = [r for r in rows if r.status is PauseChangeStatus.APPROVED]
        rows = _with_approved_history(db, campaign, rows)
        message_ids = {
            draft_id: message_id
            for draft_id, message_id in db.execute(
                select(OutreachMessage.draft_id, OutreachMessage.id).where(
                    OutreachMessage.campaign_id == campaign.id,
                    OutreachMessage.draft_id.in_([r.draft_id for r in rows if r.draft_id]),
                )
            )
        }
        # One address per person: the primary one first, so a removed lead (whose queue rows are
        # gone) still shows who it was.
        person_ids = {r.person_id for r in rows if r.person_id}
        addresses: dict[uuid.UUID, str] = {}
        for person_id, address in db.execute(
            select(PersonEmail.person_id, PersonEmail.address)
            .where(PersonEmail.person_id.in_(person_ids))
            .order_by(PersonEmail.is_primary.asc(), PersonEmail.created_at.desc())
        ):
            addresses[person_id] = address  # later rows overwrite: the primary comes last
        changes = [
            PauseChangeItem(
                id=row.id,
                kind=row.kind.value,
                lead_label=row.lead_label,
                step=row.step,
                message_id=message_ids.get(row.draft_id) if row.draft_id else None,
                recipient_address=addresses.get(row.person_id) if row.person_id else None,
                sections=_section_diffs(row),
                removed_steps=list(row.removed_steps or []),
                change_reason=row.change_reason,
                changed_by_email=_email(db, row.changed_by_id),
                changed_at=row.updated_at,
                status=row.status.value,
                admin_feedback=row.admin_feedback,
                reviewed_by_email=_email(db, row.reviewed_by_id),
                reviewed_at=row.reviewed_at,
            )
            for row in rows
        ]
        if include_unchanged:
            unchanged = _unchanged_items(db, campaign, {r.draft_id for r in rows if r.draft_id})
        view = PauseSessionView(
            id=session.id,
            status=session.status.value,
            pause_reason=session.pause_reason,
            paused_by_email=_email(db, session.paused_by_id),
            paused_at=session.paused_at,
            overall_change_note=session.overall_change_note,
            submitted_by_email=_email(db, session.submitted_by_id),
            submitted_at=session.submitted_at,
            reviewed_by_email=_email(db, session.reviewed_by_id),
            reviewed_at=session.reviewed_at,
            admin_feedback=session.admin_feedback,
        )
    return PauseReviewResponse(
        campaign_status=campaign.status.value,
        session=view,
        changes=changes,
        unchanged=unchanged,
        can_submit=can_submit,
        can_approve=can_approve,
        can_reject=can_reject,
        admin_flow=admin_flow,
        can_admin_finalize=can_admin_finalize,
    )
