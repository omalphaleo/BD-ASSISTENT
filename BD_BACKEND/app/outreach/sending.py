"""The send pipeline: claim a scheduled message, recheck everything, deliver it, record it (M5-A7).

Needed because the scheduler (scheduler.py) only gives a message a slot; nothing else sends it.
`send_message` takes one `scheduled` row through two transactions (M5-A7 decision 4):

1. Claim (committed at once): the row becomes `sending` with `claimed_by` and `claimed_at`, taken
   with FOR UPDATE SKIP LOCKED so two workers never claim the same row.
2. Process (one transaction): recheck, deliver, write the result, commit once. A crash in this
   phase rolls everything back and leaves the row `sending`; recovery.py resets it after a timeout.

Recheck, in this order, immediately before sending (D-011, D-082, D-083):
- Campaign paused, or the mailbox deactivated: the row goes back to `held` (D-015; M5-A7 6a).
  A campaign that is not running at all: the row is cancelled.
- The recipient: an address that is invalid, an opt-out on any address, a reply, Qualified or
  Handed Off, an open duplicate, or (step 1 only) cooling-off cancels this step and the rest of
  the sequence. The 90-day cooling-off applies to entering a campaign, not to its own follow-ups,
  so steps 2 and 3 ignore it (D-082, M5-A7 decision 1). The contact limit is not decided here but
  by `enforce_limits`, which defers (decision 5).
- Delay guard (run_guard.py): a slot that slipped past the sending window, or into another
  campaign's booking on the mailbox, pauses the campaign and holds its rows.
- Limits and the sending window: `enforce_limits` with this row excluded from the caps; a failure
  defers the row with its reason and wake-up time.

In graph mode (M7-B2, M7-D8) the mailbox must still be `approved`: it is re-read under a shared row
lock right after the campaign checks, so a revoke committed earlier is always seen and a revoke
in flight waits for this transaction. A mailbox that is not approved defers the row (reason
`mailbox_not_approved`, retried after MAILBOX_RECHECK_DELAY) without cancelling the sequence, so
a re-approval or a new mailbox lets it go on by itself.

In graph mode (M7-A4) the draft is created first and its id committed on its own before anything
is sent (`_store_graph_draft`, spike 03), then `deliver_message` sends that draft.
Then `deliver_message` builds and hands over the email. `EmailNotReadyError` fails the row at once
(it cannot fix itself); a non-retryable `GraphError` also fails at once with its safe reason; any
other sender error is a technical failure retried on the D-097 schedule (retries.py), pushed later
when Microsoft's 429 asked for a longer wait. A failed step cancels the later steps and alerts the
rep (decision 3, 8).
A send writes the attempt, the outbound touch and `last_contacted_at` (decision 9), and completes
the campaign when nothing is left to send. Sends are not audited one by one (m5.md section 7).
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import and_, exists, select
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record_best_effort
from app.campaigns.models import (
    Campaign,
    CampaignStatus,
    EmailDraft,
    EmailSequence,
    SequenceStatus,
)
from app.compliance.contracts import EligibilityContext, EligibilityReason
from app.compliance.eligibility import check_eligibility
from app.content.models import EmailStructureStep
from app.core.clock import now
from app.core.clock_service import refresh_offset
from app.leads.models import (
    EmailType,
    Person,
    PersonEmail,
    Touch,
    TouchChannel,
    TouchDirection,
    TouchStatus,
)
from app.mail.connection_contracts import (
    GraphAuthError,
    GraphError,
    GraphPermanentError,
    GraphThrottledError,
    graph_enabled,
)
from app.mail.contracts import SendResult
from app.mail.senders import EmailNotReadyError, deliver_message, prepare_graph_draft
from app.notifications.services import notify_failed_send
from app.outreach.calendar import load_zone, resolve_zone
from app.outreach.campaign_settings import get_effective_campaign_settings
from app.outreach.contracts import DeferReason, SendOutcome
from app.outreach.limits import enforce_limits
from app.outreach.mailbox_gate import is_sendable
from app.outreach.models import Mailbox, OutreachMessage, OutreachMessageStatus
from app.outreach.retries import (
    EMAIL_NOT_READY,
    error_class_of,
    fail_immediately,
    record_failure,
    record_success,
)
from app.outreach.run_guard import auto_pause, delay_cause
from app.outreach.settings import read_default_timezone

logger = logging.getLogger(__name__)

# Statuses that still wait to be sent: a campaign is not finished while one of its rows has one.
OPEN_STATUSES: Final = (
    OutreachMessageStatus.PLANNED,
    OutreachMessageStatus.SCHEDULED,
    OutreachMessageStatus.DEFERRED,
    OutreachMessageStatus.SENDING,
    OutreachMessageStatus.HELD,
)
# Sibling steps that are cancelled when one step cannot go; `sending` is excluded on purpose (a
# sibling being sent by another worker is never touched).
CANCELLABLE_STATUSES: Final = (
    OutreachMessageStatus.PLANNED,
    OutreachMessageStatus.SCHEDULED,
    OutreachMessageStatus.DEFERRED,
    OutreachMessageStatus.HELD,
)
# How long a row waits before it is looked at again after its mailbox was found not approved. The
# scheduler skips such rows meanwhile, so this only bounds how soon a re-approved mailbox resumes.
MAILBOX_RECHECK_DELAY: Final = timedelta(minutes=15)
# Left out of the eligibility answer here: the contact limit is decided by enforce_limits (it
# defers instead of cancelling, decision 5).
RECHECK_IGNORED_REASONS: Final = frozenset({EligibilityReason.CONTACT_LIMIT})
# Cooling-off does not apply to the follow-ups of a sequence that already started (D-082).
FOLLOW_UP_IGNORED_REASONS: Final = RECHECK_IGNORED_REASONS | {EligibilityReason.COOLING_OFF}


@dataclass(frozen=True, slots=True)
class SendRunResult:
    """What one `send_message` call did (ids and kinds only, never lead data).

    Attributes:
        claimed: False when the row was not `scheduled` and due, or another worker took it: nothing
            was done.
        outcome: How the attempt ended; None when nothing was claimed or when the row was put back
            on hold (paused campaign or deactivated mailbox), which is not a send outcome.
        reconnect_mailbox_id: Set when Microsoft refused the mailbox's access (M7-A4): the task
            queues the owner's "reconnect needed" alert by name, because this service is
            synchronous and `outreach` may not import `notifications` tasks. Id only, no data.
    """

    claimed: bool
    outcome: SendOutcome | None = None
    reconnect_mailbox_id: uuid.UUID | None = None


NOT_CLAIMED: Final = SendRunResult(claimed=False)


def _release_claim(message: OutreachMessage) -> None:
    """Clear the claim fields together (the table requires both or neither)."""
    message.claimed_by = None
    message.claimed_at = None


def claim_message(db: Session, message_id: uuid.UUID, worker_id: str) -> bool:
    """Phase 1: take one due `scheduled` row for this worker and commit the claim.

    Args:
        db: Open session; this function commits (or rolls back when it claims nothing).
        message_id: The queue row to send.
        worker_id: A label for this worker, stored in `claimed_by`.

    Returns:
        True when the row is now `sending` and owned by this worker.
    """
    current = now()
    message = db.scalars(
        select(OutreachMessage)
        .where(
            OutreachMessage.id == message_id,
            OutreachMessage.status == OutreachMessageStatus.SCHEDULED,
            OutreachMessage.scheduled_for <= current,
        )
        # SKIP LOCKED: a row another worker holds is not waited for, it is simply not ours.
        .with_for_update(skip_locked=True)
    ).one_or_none()
    if message is None:
        db.rollback()
        return False
    message.status = OutreachMessageStatus.SENDING
    message.claimed_by = worker_id
    message.claimed_at = current
    db.commit()
    return True


def _cancel_open_siblings(db: Session, message: OutreachMessage) -> None:
    """Cancel every other waiting step of the message's sequence (D-082: the sequence stops)."""
    draft = db.get(EmailDraft, message.draft_id)
    assert draft is not None  # CASCADE parent of the queue row
    siblings = db.scalars(
        select(OutreachMessage)
        .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
        .where(
            EmailDraft.sequence_id == draft.sequence_id,
            OutreachMessage.id != message.id,
            OutreachMessage.status.in_(CANCELLABLE_STATUSES),
        )
        .with_for_update()
    )
    for sibling in siblings:
        sibling.status = OutreachMessageStatus.CANCELLED
        sibling.scheduled_for = None
        sibling.next_retry_at = None
        sibling.defer_reason = None


def cancel_sequence(db: Session, message: OutreachMessage) -> None:
    """Cancel this row and every other open step of its sequence."""
    message.status = OutreachMessageStatus.CANCELLED
    message.scheduled_for = None
    message.next_retry_at = None
    message.defer_reason = None
    _release_claim(message)
    _cancel_open_siblings(db, message)


def cancel_remaining_steps(db: Session, sent_message: OutreachMessage) -> None:
    """Cancel every other open step of a sequence and leave `sent_message` itself untouched.

    Needed by the reply pipeline (M6-A5): when a prospect answers a step that was already sent,
    only the later steps may be cancelled; `cancel_sequence` would also overwrite the sent
    row's status. A step being sent by another worker is never touched (CANCELLABLE_STATUSES).

    Args:
        db: Session of the caller's transaction; the caller commits.
        sent_message: A queue row of the sequence, normally the step the prospect replied to.
    """
    _cancel_open_siblings(db, sent_message)


def _hold(message: OutreachMessage) -> None:
    """Put the row back on hold with no slot; a resume re-plans it (D-015)."""
    message.status = OutreachMessageStatus.HELD
    message.scheduled_for = None
    message.next_retry_at = None
    message.defer_reason = None
    _release_claim(message)


def _defer_for_unapproved_mailbox(message: OutreachMessage) -> SendRunResult:
    """Put the row back to `deferred` because its mailbox is not approved (M7-D8).

    The sequence is not cancelled: the row keeps its place and the scheduler picks it up again
    once the mailbox is approved. Nothing is notified or audited per row (B3/B4 own the alert).
    """
    message.status = OutreachMessageStatus.DEFERRED
    message.defer_reason = str(DeferReason.MAILBOX_NOT_APPROVED)
    message.next_retry_at = now() + MAILBOX_RECHECK_DELAY
    message.scheduled_for = None
    _release_claim(message)
    return SendRunResult(claimed=True, outcome=SendOutcome.DEFERRED)


def _mailbox_still_sendable(db: Session, mailbox: Mailbox) -> bool:
    """Re-read the mailbox under a shared row lock and apply the approval gate.

    The lock makes a concurrent revoke (an UPDATE of the same row) wait until this transaction
    ends; populate_existing refreshes a copy loaded earlier. In graph mode the lock is released
    by the draft commit, before the Microsoft call, on purpose (no lock across a network call).
    """
    fresh = db.scalars(
        select(Mailbox)
        .where(Mailbox.id == mailbox.id)
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    ).one()
    return is_sendable(fresh)


def complete_campaign_if_done(db: Session, campaign: Campaign) -> bool:
    """Mark a running campaign `completed` when none of its rows is waiting any more.

    `sent`, `cancelled` and `failed` rows count as finished (decision 9). Flushes first so the
    caller's pending status changes are part of the check.

    Returns:
        True when the campaign was completed by this call.
    """
    db.flush()
    if campaign.status != CampaignStatus.RUNNING:
        return False
    waiting = db.scalar(
        select(
            exists().where(
                OutreachMessage.campaign_id == campaign.id,
                OutreachMessage.status.in_(OPEN_STATUSES),
            )
        )
    )
    if waiting:
        return False
    campaign.status = CampaignStatus.COMPLETED
    # Activity timeline (T-537): "campaign completed". Best effort, so it never blocks the send.
    record_best_effort(
        db,
        action=AuditAction.CAMPAIGN_COMPLETED,
        object_type="campaign",
        object_id=str(campaign.id),
    )
    return True


def finalize_sent(
    db: Session,
    message: OutreachMessage,
    campaign: Campaign,
    sent_at: datetime,
    started_at: datetime,
) -> None:
    """Record a successful send: `sent`, the attempt, the outbound touch, `last_contacted_at`.

    The touch and `last_contacted_at` are what the contact limit, the minimum gap and the
    cooling-off read, so they are written in the same transaction as the status (decision 9).
    Also used by recovery.py when a crash left a stored copy behind.
    """
    record_success(db, message, started_at)
    message.status = OutreachMessageStatus.SENT
    message.sent_at = sent_at
    message.defer_reason = None
    message.next_retry_at = None
    _release_claim(message)
    db.add(
        Touch(
            person_id=message.person_id,
            channel=TouchChannel.EMAIL,
            direction=TouchDirection.OUTBOUND,
            rep_id=campaign.owner_id,
            status=TouchStatus.SENT,
            occurred_at=sent_at,
            campaign_id=campaign.id,
            outreach_message_id=message.id,
        )
    )
    person = db.get(Person, message.person_id)
    assert person is not None  # CASCADE parent of the queue row
    # Only ever forward: an older import date must not move the contact time back.
    if person.last_contacted_at is None or person.last_contacted_at < sent_at:
        person.last_contacted_at = sent_at
    complete_campaign_if_done(db, campaign)


def _stop_sequence_after_failure(db: Session, message: OutreachMessage, campaign: Campaign) -> None:
    """A step used up its attempts: cancel the later steps, alert the rep, maybe finish."""
    _cancel_open_siblings(db, message)
    notify_failed_send(db, message)
    complete_campaign_if_done(db, campaign)


def _recipient_blocks(
    db: Session,
    message: OutreachMessage,
    person: Person,
    step: EmailStructureStep,
    cooling_off_days: int,
) -> bool:
    """True when the recipient may no longer be emailed (the whole sequence is cancelled).

    The address itself must still be a usable work address (D-072, D-096), and the person must
    pass the one eligibility service, with the contact limit left to `enforce_limits` and
    cooling-off ignored for follow-ups.
    """
    address = db.get(PersonEmail, message.person_email_id)
    if address is None or address.type != EmailType.WORK or address.is_invalid:
        return True
    is_follow_up = step != EmailStructureStep.FIRST_EMAIL
    ignored = FOLLOW_UP_IGNORED_REASONS if is_follow_up else RECHECK_IGNORED_REASONS
    context = EligibilityContext(now=now(), cooling_off_days=cooling_off_days)
    return not check_eligibility(db, person, context, ignore_reasons=ignored).eligible


def _process_claimed(db: Session, message: OutreachMessage, started_at: datetime) -> SendRunResult:
    """Phase 2 on a row this worker holds: recheck, deliver, write the result (no commit)."""
    campaign = db.get(Campaign, message.campaign_id)
    mailbox = db.get(Mailbox, message.mailbox_id)
    draft = db.get(EmailDraft, message.draft_id)
    person = db.get(Person, message.person_id)
    # All are CASCADE or RESTRICT parents of the queue row, so they exist while it does.
    assert campaign is not None
    assert mailbox is not None
    assert draft is not None
    assert person is not None

    # A lead that is not approved (for example its approval was cleared by a changed file while
    # the campaign was paused) never sends; the row stays held until the admin approves it again
    # and the rep resumes (T-218, T-224). Waiting or rejected leads are never planned at all.
    sequence = db.get(EmailSequence, draft.sequence_id)
    if (
        campaign.status == CampaignStatus.PAUSED
        or not mailbox.is_active
        or sequence is None
        or sequence.status != SequenceStatus.APPROVED
    ):
        _hold(message)
        return SendRunResult(claimed=True)
    if campaign.status != CampaignStatus.RUNNING:
        cancel_sequence(db, message)
        complete_campaign_if_done(db, campaign)
        return SendRunResult(claimed=True, outcome=SendOutcome.CANCELLED)

    # Mailbox Approval Gate at send time (M7-B2): a mailbox revoked or rejected after the row was
    # scheduled must not send. Placed after the paused/cancelled checks so those still win.
    if not _mailbox_still_sendable(db, mailbox):
        return _defer_for_unapproved_mailbox(message)

    # The campaign's effective settings (approved override, else global); cooling-off and the
    # contact limit are never overridable, so the compliance recheck is unchanged (T-358).
    limits = get_effective_campaign_settings(db, campaign)
    if _recipient_blocks(db, message, person, draft.step, limits.cooling_off_days):
        # Activity timeline (T-537): the compliance gate stopped this lead. Reason code and ids
        # only; the eligibility reason itself is not stored here (planning keeps its own counts).
        record_best_effort(
            db,
            action=AuditAction.CAMPAIGN_LEAD_SKIPPED,
            object_type="campaign",
            object_id=str(campaign.id),
            summary={
                "person_id": str(message.person_id),
                "step": draft.step.value,
                "reason": "no_longer_eligible",
            },
        )
        cancel_sequence(db, message)
        complete_campaign_if_done(db, campaign)
        return SendRunResult(claimed=True, outcome=SendOutcome.CANCELLED)

    default_zone = load_zone(read_default_timezone(db))
    zone = resolve_zone(person.timezone, person.country, default_zone).zone
    current = now()
    due_at = message.scheduled_for or message.planned_for
    cause = delay_cause(db, message, due_at, zone, limits, current)
    if cause is not None:
        auto_pause(db, campaign.id, cause, limits)
        _hold(message)
        return SendRunResult(claimed=True)
    verdict = enforce_limits(
        db, message, person, limits, default_zone, zone, current, exclude_message_id=message.id
    )
    if not verdict.allowed:
        message.status = OutreachMessageStatus.DEFERRED
        message.defer_reason = str(verdict.reason)
        message.next_retry_at = verdict.retry_at
        message.scheduled_for = None
        _release_claim(message)
        return SendRunResult(claimed=True, outcome=SendOutcome.DEFERRED)

    return _deliver(db, message, campaign, started_at)


def _store_graph_draft(db: Session, message: OutreachMessage) -> bool:
    """Graph mode: create the draft, commit its id, and take the row lock again (M7-A4).

    The draft id must be durable before the email is sent, so a crash or retry can ask Microsoft
    about it instead of creating a second email (spike 03, T-497 decision 2). The write sits in a
    savepoint (a failure leaves no half-written state) and is committed on its own, which also
    releases the row lock; the row stays `sending` with our claim, so no other worker can take
    it. Afterwards the row is locked again and checked: if recovery reset it meanwhile, this
    worker no longer owns it.

    Returns:
        True when this worker still owns the row and may go on; False when the claim was lost.

    Raises:
        EmailNotReadyError: The email cannot be built (see `senders.prepare_email`).
        GraphError: A gate refused the send or Microsoft failed.
    """
    worker_id = message.claimed_by
    message_id = message.id
    with db.begin_nested():
        created = prepare_graph_draft(db, message)
    if not created:
        return True
    db.commit()
    still_ours = db.scalars(
        select(OutreachMessage.id)
        .where(
            OutreachMessage.id == message_id,
            OutreachMessage.status == OutreachMessageStatus.SENDING,
            OutreachMessage.claimed_by == worker_id,
        )
        .with_for_update()
    ).one_or_none()
    return still_ours is not None


def _record_graph_failure(
    db: Session, message: OutreachMessage, error: GraphError, started_at: datetime
) -> SendOutcome:
    """Record a classified Graph failure (T-497 decisions 8 and 9).

    A non-retryable error fails the row at once with its safe reason (a bad recipient or a refused
    mailbox is not fixed by waiting 30 minutes, 4 hours and 20 hours); a retryable one follows the
    D-097 schedule, pushed later when a 429 asked for a longer wait (never earlier).
    """
    if not error.retryable:
        return fail_immediately(db, message, error.reason, started_at)
    outcome = record_failure(db, message, error_class_of(error), started_at)
    wait = error.retry_after_seconds if isinstance(error, GraphThrottledError) else None
    if outcome == SendOutcome.RETRY_SCHEDULED and wait and message.next_retry_at is not None:
        requested = now() + timedelta(seconds=wait)
        if requested > message.next_retry_at:
            message.next_retry_at = requested
            message.scheduled_for = requested
    return outcome


def _deliver(
    db: Session, message: OutreachMessage, campaign: Campaign, started_at: datetime
) -> SendRunResult:
    """Hand the email to the sender and record the outcome of the attempt."""
    result: SendResult | None = None
    reconnect_mailbox_id: uuid.UUID | None = None
    try:
        if graph_enabled() and not _store_graph_draft(db, message):
            db.rollback()  # recovery took the row over; write nothing for it
            return SendRunResult(claimed=True)
        # A savepoint: if delivery fails half way, its writes (thread, copy) roll back and the
        # attempt is recorded cleanly in the outer transaction.
        with db.begin_nested():
            result = deliver_message(db, message)
    except EmailNotReadyError:
        # Not a sender failure and retrying cannot fix it (decision 6b): fail at once.
        outcome = fail_immediately(db, message, EMAIL_NOT_READY, started_at)
    except GraphPermanentError as error:
        # The sender's gate uses the same word as DeferReason (a test keeps them equal); `outreach`
        # may not import `mail` internals (test_m5_imports), so the word is compared here.
        if error.reason == DeferReason.MAILBOX_NOT_APPROVED:
            # Revoked between the recheck and the send: wait like the recheck does (M7-D8), do
            # not fail the sequence. The draft id is already stored, so the retry reuses it.
            return _defer_for_unapproved_mailbox(message)
        outcome = _record_graph_failure(db, message, error, started_at)
    except GraphError as error:
        outcome = _record_graph_failure(db, message, error, started_at)
        if isinstance(error, GraphAuthError):
            reconnect_mailbox_id = message.mailbox_id  # the task queues the owner's alert
    except Exception as error:  # noqa: BLE001 - the Sender contract: any sender error is retryable
        outcome = record_failure(db, message, error_class_of(error), started_at)
    else:
        finalize_sent(db, message, campaign, result.sent_at, started_at)
        return SendRunResult(claimed=True, outcome=SendOutcome.SENT)
    if outcome == SendOutcome.FAILED:
        _stop_sequence_after_failure(db, message, campaign)
    return SendRunResult(claimed=True, outcome=outcome, reconnect_mailbox_id=reconnect_mailbox_id)


def send_message(db: Session, message_id: uuid.UUID, worker_id: str) -> SendRunResult:
    """Send one `scheduled` message: claim it, recheck, deliver, record, commit.

    Safe to call twice for the same row and from two workers: only the one that claims the row
    does anything, and a repeat after a crash finds the stored copy (the mock sender is
    idempotent per queue row).

    Args:
        db: Open session; this function owns the transactions and commits.
        message_id: The queue row to send.
        worker_id: Label of this worker, stored in `claimed_by`.

    Returns:
        What happened. `claimed` is False when the row was not due or another worker had it.
    """
    # The worker has its own process clock: copy the admin's saved test-clock offset first.
    refresh_offset(db)
    if not claim_message(db, message_id, worker_id):
        return NOT_CLAIMED
    started_at = now()
    message = db.scalars(
        select(OutreachMessage)
        .where(
            and_(
                OutreachMessage.id == message_id,
                OutreachMessage.status == OutreachMessageStatus.SENDING,
                OutreachMessage.claimed_by == worker_id,
            )
        )
        .with_for_update()
    ).one_or_none()
    if message is None:
        # Recovery reset the row between the two phases; whoever owns it now is not us.
        db.rollback()
        return NOT_CLAIMED
    try:
        run = _process_claimed(db, message, started_at)
    except Exception:
        # A bug or a lost connection: undo this phase; the row stays `sending` and recovery.py
        # resets it after the timeout, so nothing is lost and nothing is sent twice.
        db.rollback()
        raise
    db.commit()
    logger.info("send_message: outcome=%s", run.outcome)
    return run
