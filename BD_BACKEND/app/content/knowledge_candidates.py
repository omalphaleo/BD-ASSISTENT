"""Proof-point candidate service: list, approve, edit, reject, rescue, in bulk too (T-607).

Needed because the AI only proposes: an admin decides, once, per proof point. Approving creates
a knowledge item of the existing type case_study that is approved from the start (the decision is
the approval) and queues the existing embedding job; only approved and embedded items ever reach
the email writer. Rejected candidates are remembered by the hash of their normalised text, so
importing the same material again never shows them again (see known_candidate_hashes). Every
write re-checks the admin permission, locks the candidate row, and audits ids and counts, never
the text. This module may not import `ai`.
"""

import logging
import re
import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.content.knowledge import EmbeddingQueue, create_approved_item
from app.content.knowledge_source_schemas import (
    AUTO_REASON_LABELS,
    CandidateBulkResponse,
    CandidateListResponse,
    CandidateResponse,
)
from app.content.models import (
    CandidateReviewState,
    CandidateVerdict,
    KnowledgeCandidate,
    KnowledgeChunk,
    KnowledgeItemType,
    KnowledgeSource,
)
from app.core.clock import now
from app.core.models import User
from app.core.permissions import Permission, PermissionDeniedError, has_permission

logger = logging.getLogger(__name__)

AUDIT_OBJECT_TYPE = "knowledge_candidate"
# Proof points are case studies in the existing item type, so the type CHECK is unchanged.
PROOF_POINT_ITEM_TYPE = KnowledgeItemType.CASE_STUDY
MAX_TITLE_CHARS = 80
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
# Earlier texts compared against new candidates for near-duplicates (newest first).
MAX_COMPARED_TEXTS = 5000
_WHITESPACE = re.compile(r"\s+")


class CandidateNotFoundError(Exception):
    """No candidate has this ID."""


class CandidateStateError(Exception):
    """The candidate's state does not allow the action (for example approving a hidden one)."""


def _require(actor: User, permission: Permission) -> None:
    """Re-check a capability inside the service (a hidden button is not access control).

    Raises:
        PermissionDeniedError: the actor's role does not grant the capability.
    """
    if not has_permission(actor, permission):
        raise PermissionDeniedError


def known_candidate_hashes(db: Session, hashes: Sequence[str]) -> set[str]:
    """Which of these hashes already belong to a candidate that was not retired with its source.

    This is the rejection memory (and "approved stays approved"): the pipeline drops a freshly
    written candidate whose hash is returned, so a rejected, approved or still-waiting proof
    point never appears twice.
    """
    if not hashes:
        return set()
    return set(
        db.scalars(
            select(KnowledgeCandidate.content_hash).where(
                KnowledgeCandidate.content_hash.in_(list(hashes)),
                KnowledgeCandidate.review_state != CandidateReviewState.RETIRED,
            )
        )
    )


def earlier_candidate_texts(db: Session) -> list[str]:
    """Texts of earlier candidates for near-duplicate checks (not retired), newest first."""
    return list(
        db.scalars(
            select(KnowledgeCandidate.text)
            .where(KnowledgeCandidate.review_state != CandidateReviewState.RETIRED)
            .order_by(KnowledgeCandidate.created_at.desc())
            .limit(MAX_COMPARED_TEXTS)
        )
    )


def item_title(text: str) -> str:
    """A short title for the knowledge item: the first words of the proof point, at most 80."""
    flat = _WHITESPACE.sub(" ", text).strip()
    if len(flat) <= MAX_TITLE_CHARS:
        return flat
    cut = flat.rfind(" ", 0, MAX_TITLE_CHARS - 1)
    return f"{flat[: cut if cut > 0 else MAX_TITLE_CHARS - 1].rstrip(' ,;:.')}…"


def _to_response(
    candidate: KnowledgeCandidate, chunk: KnowledgeChunk, source: KnowledgeSource
) -> CandidateResponse:
    """Build the response for one candidate with its chunk and source name."""
    return CandidateResponse(
        id=candidate.id,
        source_id=candidate.source_id,
        source_name=source.name,
        chunk_id=candidate.chunk_id,
        text=candidate.text,
        verdict=candidate.verdict,
        auto_reason=candidate.auto_reason,
        auto_reason_label=(
            AUTO_REASON_LABELS[candidate.auto_reason] if candidate.auto_reason else None
        ),
        review_state=candidate.review_state,
        knowledge_item_id=candidate.knowledge_item_id,
        reviewed_at=candidate.reviewed_at,
        created_at=candidate.created_at,
        source_text=chunk.text,
        source_location=chunk.location,
    )


def _respond(db: Session, candidate: KnowledgeCandidate) -> CandidateResponse:
    """Response for a single candidate."""
    chunk = db.get(KnowledgeChunk, candidate.chunk_id)
    source = db.get(KnowledgeSource, candidate.source_id)
    assert chunk is not None and source is not None  # foreign keys guarantee both rows
    return _to_response(candidate, chunk, source)


def list_candidates(
    db: Session,
    actor: User,
    *,
    source_id: uuid.UUID | None = None,
    verdict: CandidateVerdict = CandidateVerdict.PENDING,
    review_state: CandidateReviewState = CandidateReviewState.PENDING,
    limit: int = DEFAULT_LIST_LIMIT,
    offset: int = 0,
) -> CandidateListResponse:
    """List candidates in the order they appear in their source (every role may read, D-113).

    By default only the survivors still waiting for the admin are returned (verdict pending,
    review pending). `verdict=auto_rejected` lists the hidden ones so one can be rescued.

    Raises:
        PermissionDeniedError: the actor may not view content settings.
    """
    _require(actor, Permission.VIEW_CONTENT_CONFIG)
    query = (
        select(KnowledgeCandidate, KnowledgeChunk, KnowledgeSource)
        .join(KnowledgeChunk, KnowledgeChunk.id == KnowledgeCandidate.chunk_id)
        .join(KnowledgeSource, KnowledgeSource.id == KnowledgeCandidate.source_id)
        .where(
            KnowledgeCandidate.verdict == verdict,
            KnowledgeCandidate.review_state == review_state,
        )
        .order_by(
            KnowledgeSource.created_at.desc(),
            KnowledgeChunk.chunk_index,
            KnowledgeCandidate.created_at,
            KnowledgeCandidate.id,
        )
    )
    if source_id is not None:
        query = query.where(KnowledgeCandidate.source_id == source_id)
    rows = db.execute(query).all()
    page = rows[offset : offset + max(1, min(limit, MAX_LIST_LIMIT))]
    return CandidateListResponse(
        items=[_to_response(candidate, chunk, source) for candidate, chunk, source in page],
        total=len(rows),
    )


def get_candidate(db: Session, actor: User, candidate_id: uuid.UUID) -> CandidateResponse:
    """Return one candidate with its source text (every role may read).

    Raises:
        PermissionDeniedError: the actor may not view content settings.
        CandidateNotFoundError: no candidate has this ID.
    """
    _require(actor, Permission.VIEW_CONTENT_CONFIG)
    candidate = db.get(KnowledgeCandidate, candidate_id)
    if candidate is None:
        raise CandidateNotFoundError
    return _respond(db, candidate)


def _load(db: Session, candidate_id: uuid.UUID) -> KnowledgeCandidate:
    """Load one candidate locked for update, so two admins cannot decide it twice.

    Raises:
        CandidateNotFoundError: no candidate has this ID.
    """
    candidate = db.execute(
        select(KnowledgeCandidate).where(KnowledgeCandidate.id == candidate_id).with_for_update()
    ).scalar_one_or_none()
    if candidate is None:
        raise CandidateNotFoundError
    return candidate


def _audit(
    db: Session,
    action: AuditAction,
    actor: User,
    candidate: KnowledgeCandidate,
    ip_address: str | None,
    summary: dict[str, object],
) -> None:
    """Write one audit row: the candidate id plus ids and flags, never its text."""
    record(
        db,
        action=action,
        actor_user_id=actor.id,
        object_type=AUDIT_OBJECT_TYPE,
        object_id=str(candidate.id),
        summary={"source_id": str(candidate.source_id), **summary},
        ip_address=ip_address,
    )


def _approve_loaded(
    db: Session,
    actor: User,
    candidate: KnowledgeCandidate,
    new_text: str | None,
    ip_address: str | None,
) -> uuid.UUID:
    """Approve one locked candidate without committing; returns the new knowledge item id.

    Raises:
        CandidateStateError: the candidate is hidden by the filters (rescue it first) or was
            already decided or retired.
    """
    if (
        candidate.review_state is not CandidateReviewState.PENDING
        or candidate.verdict is not CandidateVerdict.PENDING
    ):
        raise CandidateStateError
    edited = new_text is not None and new_text != candidate.text
    if new_text is not None:
        # content_hash is not touched: it stays the hash of the AI's wording, the memory key.
        candidate.text = new_text
    item = create_approved_item(
        db,
        actor,
        item_type=PROOF_POINT_ITEM_TYPE,
        title=item_title(candidate.text),
        body=candidate.text,
        ip_address=ip_address,
    )
    candidate.review_state = CandidateReviewState.APPROVED
    candidate.knowledge_item_id = item.id
    candidate.reviewed_by = actor.id
    candidate.reviewed_at = now()
    db.flush()
    _audit(
        db,
        AuditAction.KB_CANDIDATE_APPROVED,
        actor,
        candidate,
        ip_address,
        {"knowledge_item_id": str(item.id), "edited": edited},
    )
    return item.id


def _queue_embeddings(queue: EmbeddingQueue, item_ids: Sequence[uuid.UUID]) -> None:
    """Queue the embedding job for each new item, after the commit that created them."""
    for item_id in item_ids:
        if not queue(item_id):
            logger.info("embedding job already queued item_id=%s", item_id)


def approve_candidate(
    db: Session,
    actor: User,
    candidate_id: uuid.UUID,
    queue: EmbeddingQueue,
    *,
    text: str | None = None,
    ip_address: str | None = None,
) -> CandidateResponse:
    """Approve one candidate, optionally with edited wording (admin only; one-time review).

    Creates an approved case_study knowledge item, queues its embedding job, and marks the
    candidate approved. The item is used by the email writer only once its vector exists.

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        CandidateNotFoundError: no candidate has this ID.
        CandidateStateError: hidden by the filters (rescue first), or already decided.
    """
    _require(actor, Permission.EDIT_CONTENT_CONFIG)
    candidate = _load(db, candidate_id)
    item_id = _approve_loaded(db, actor, candidate, text, ip_address)
    db.commit()
    _queue_embeddings(queue, [item_id])
    return _respond(db, candidate)


def _reject_loaded(
    db: Session, actor: User, candidate: KnowledgeCandidate, ip_address: str | None
) -> None:
    """Reject one locked candidate without committing.

    Raises:
        CandidateStateError: the candidate was already decided or retired.
    """
    if candidate.review_state is not CandidateReviewState.PENDING:
        raise CandidateStateError
    candidate.review_state = CandidateReviewState.REJECTED
    candidate.reviewed_by = actor.id
    candidate.reviewed_at = now()
    db.flush()
    _audit(
        db,
        AuditAction.KB_CANDIDATE_REJECTED,
        actor,
        candidate,
        ip_address,
        {"verdict": candidate.verdict.value},
    )


def reject_candidate(
    db: Session, actor: User, candidate_id: uuid.UUID, *, ip_address: str | None = None
) -> CandidateResponse:
    """Reject one candidate (admin only). Its hash is remembered, so it is never shown again.

    A hidden (auto-rejected) candidate may be rejected too, which confirms the filter's choice.

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        CandidateNotFoundError: no candidate has this ID.
        CandidateStateError: already decided or retired.
    """
    _require(actor, Permission.EDIT_CONTENT_CONFIG)
    candidate = _load(db, candidate_id)
    _reject_loaded(db, actor, candidate, ip_address)
    db.commit()
    return _respond(db, candidate)


def rescue_candidate(
    db: Session, actor: User, candidate_id: uuid.UUID, *, ip_address: str | None = None
) -> CandidateResponse:
    """Bring a hidden (auto-rejected) candidate back into the review list (admin only).

    It then waits like any other candidate; nothing is approved by rescuing.

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        CandidateNotFoundError: no candidate has this ID.
        CandidateStateError: the candidate is not hidden, or was already decided or retired.
    """
    _require(actor, Permission.EDIT_CONTENT_CONFIG)
    candidate = _load(db, candidate_id)
    if (
        candidate.verdict is not CandidateVerdict.AUTO_REJECTED
        or candidate.review_state is not CandidateReviewState.PENDING
    ):
        raise CandidateStateError
    reason = candidate.auto_reason.value if candidate.auto_reason else None
    candidate.verdict = CandidateVerdict.PENDING
    candidate.auto_reason = None
    db.flush()
    _audit(
        db, AuditAction.KB_CANDIDATE_RESCUED, actor, candidate, ip_address, {"auto_reason": reason}
    )
    db.commit()
    return _respond(db, candidate)


def bulk_approve(
    db: Session,
    actor: User,
    candidate_ids: Sequence[uuid.UUID],
    queue: EmbeddingQueue,
    *,
    ip_address: str | None = None,
) -> CandidateBulkResponse:
    """Approve many candidates at once as written (admin only).

    All changes are committed together, then each new item's embedding job is queued. A
    candidate that does not exist, is hidden or was already decided is skipped and counted, not
    an error, so one stale row never blocks the rest.

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
    """
    _require(actor, Permission.EDIT_CONTENT_CONFIG)
    item_ids: list[uuid.UUID] = []
    skipped = 0
    # Sorted so two overlapping bulk calls lock rows in the same order and cannot deadlock.
    for candidate_id in sorted(set(candidate_ids)):
        try:
            candidate = _load(db, candidate_id)
            item_ids.append(_approve_loaded(db, actor, candidate, None, ip_address))
        except (CandidateNotFoundError, CandidateStateError):
            skipped += 1
    db.commit()
    _queue_embeddings(queue, item_ids)
    return CandidateBulkResponse(
        succeeded=len(item_ids), skipped=skipped, knowledge_item_ids=item_ids
    )


def bulk_reject(
    db: Session,
    actor: User,
    candidate_ids: Sequence[uuid.UUID],
    *,
    ip_address: str | None = None,
) -> CandidateBulkResponse:
    """Reject many candidates at once (admin only); skips missing or already decided ones.

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
    """
    _require(actor, Permission.EDIT_CONTENT_CONFIG)
    done = 0
    skipped = 0
    for candidate_id in sorted(set(candidate_ids)):
        try:
            _reject_loaded(db, actor, _load(db, candidate_id), ip_address)
            done += 1
        except (CandidateNotFoundError, CandidateStateError):
            skipped += 1
    db.commit()
    return CandidateBulkResponse(succeeded=done, skipped=skipped, knowledge_item_ids=[])
