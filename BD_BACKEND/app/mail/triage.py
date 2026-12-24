"""Decide what a stored reply is: bounce, unsubscribe request, or an AI-classified answer (M6-A5).

Needed because every reply must be sorted before anything acts on it, and the safety rules must
never depend on the AI (D-080, D-094, D-096, plan rule on fixed rules first). `triage_inbound`
runs a bounce check, then the unsubscribe rule, then the AI classifier, and writes at most one
`ReplyClassification` per reply. `reply_actions.py` applies the result; the poller task (M6-A6)
and the Simulate endpoint (M6-A7) call both. It never commits; the caller owns the transaction.
`mail` may import `ai` here only: this is the one file the import guard allows to.
"""

import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.adapter import AiProvider, AiUnavailableError, build_provider
from app.ai.classify import classify_reply, read_classify_model
from app.config import Settings
from app.mail.bounce_intake import record_bounce
from app.mail.detection import detect_bounce, detect_unsubscribe
from app.mail.models import (
    BounceRecord,
    ClassificationMethod,
    InboundMessage,
    ReplyCategory,
    ReplyClassification,
)
from app.mail.reply_contracts import InboundCandidate
from app.mail.reply_settings import read_confidence_threshold

# Other mail files (poller, the M6-A7 simulate route) name the provider type through this alias,
# because this is the only mail file the import guard lets import `app.ai.adapter`.
TriageProvider = AiProvider


def build_triage_provider(settings: Settings) -> TriageProvider | None:
    """The AI provider for triage, or None when AI is off (no GROQ_API_KEY).

    None is not an error: triage then runs its fixed rules and gives `unclassified` to the rest
    (D-094), so a missing key never blocks unsubscribe or bounce handling. The one place that
    builds it, shared by the triage job and the Simulate endpoint.
    """
    try:
        return build_provider(settings)
    except AiUnavailableError:
        return None


@dataclass(frozen=True)
class TriageResult:
    """What triage decided about one stored reply.

    Exactly one of the two is set: `bounce` for a delivery-failure notice (it has no category,
    M6-A5 decision 5) or `classification` for a real reply.
    """

    classification: ReplyClassification | None = None
    bounce: BounceRecord | None = None


def _candidate_from(inbound: InboundMessage) -> InboundCandidate:
    """Rebuild the detection input from the stored row (M6-A5 decision 2).

    The stored message keeps the sender, subject, body and In-Reply-To, which is all the fixed
    rules read, so triage can run in its own job from the message id alone and can be retried.
    """
    return InboundCandidate(
        mailbox_id=inbound.mailbox_id,
        internet_message_id=inbound.internet_message_id,
        from_address=inbound.from_address,
        subject=inbound.subject,
        body_text=inbound.body_text,
        received_at=inbound.received_at,
        in_reply_to=inbound.in_reply_to,
        is_simulated=inbound.is_simulated,
    )


def _existing_classification(db: Session, inbound_id: uuid.UUID) -> ReplyClassification | None:
    """The classification already stored for this reply, if a previous run wrote it."""
    return db.scalars(
        select(ReplyClassification).where(ReplyClassification.inbound_message_id == inbound_id)
    ).one_or_none()


def _store_classification(
    db: Session,
    inbound: InboundMessage,
    category: ReplyCategory,
    method: ClassificationMethod,
    confidence: Decimal | None = None,
    model_name: str | None = None,
) -> ReplyClassification:
    """Insert the one classification of this reply; a concurrent identical insert wins instead."""
    row = ReplyClassification(
        inbound_message_id=inbound.id,
        category=category,
        method=method,
        confidence=confidence,
        model_name=model_name,
    )
    try:
        # Savepoint: only this insert rolls back if another worker classified the reply first.
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        existing = _existing_classification(db, inbound.id)
        if existing is None:
            raise
        return existing
    return row


def classify_by_unsubscribe_rule(db: Session, inbound: InboundMessage) -> ReplyClassification:
    """Store "unsubscribe" decided by the fixed rule; no AI is involved (D-080)."""
    return _store_classification(
        db, inbound, ReplyCategory.UNSUBSCRIBE, ClassificationMethod.RULE
    )


def _classify_with_ai(
    db: Session,
    inbound: InboundMessage,
    provider: AiProvider | None,
    settings: Settings,
) -> ReplyClassification:
    """Ask the classifier; no provider or an unusable answer is "unclassified" (D-094)."""
    if provider is None:
        return _store_classification(
            db, inbound, ReplyCategory.UNCLASSIFIED, ClassificationMethod.AI
        )
    result = classify_reply(
        db,
        inbound.body_text,
        provider=provider,
        settings=settings,
        threshold=read_confidence_threshold(db),
    )
    # The model name is kept only when the model actually answered.
    model_name = read_classify_model(db) if result.confidence is not None else None
    return _store_classification(
        db,
        inbound,
        ReplyCategory(result.category.value),
        ClassificationMethod.AI,
        confidence=result.confidence,
        model_name=model_name,
    )


def triage_inbound(
    db: Session,
    inbound: InboundMessage,
    *,
    provider: AiProvider | None,
    settings: Settings,
) -> TriageResult:
    """Classify one stored reply, running the fixed rules before any AI call.

    Order: a bounce notice is recorded first (so a mail-daemon notice that quotes our
    "Unsubscribe" footer can never be mistaken for an opt-out request and the bounced address
    is always invalidated); then the unsubscribe rule (category `unsubscribe`, method `rule`,
    no AI call); then the AI classifier. Running it again for the same reply returns the stored
    result and calls nothing, so a retried job is safe.

    Args:
        db: Session of the caller's transaction; the caller commits.
        inbound: The stored reply.
        provider: The model provider, or None when it could not be built; None gives
            `unclassified` after the rules have run, never an error.
        settings: App settings (AI timeout and retries).

    Returns:
        The bounce record or the reply's classification.
    """
    existing = _existing_classification(db, inbound.id)
    if existing is not None:
        return TriageResult(classification=existing)
    candidate = _candidate_from(inbound)
    bounce_signal = detect_bounce(candidate)
    if bounce_signal is not None:
        return TriageResult(bounce=record_bounce(db, inbound, bounce_signal))
    if detect_unsubscribe(candidate) is not None:
        return TriageResult(classification=classify_by_unsubscribe_rule(db, inbound))
    return TriageResult(classification=_classify_with_ai(db, inbound, provider, settings))
