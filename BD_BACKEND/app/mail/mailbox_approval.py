"""Mailbox Approval Gate decisions: list pending connections, approve, reject, revoke (M7-B3).

Needed because a Rep's Microsoft connection starts as `pending_approval` and may only send once an
Admin approves it (plan 11.4, T-470); an Admin can also reject a request or revoke an approval.
`mail/mailbox_approval_api.py` calls these functions, A7's connect callback calls
`reset_on_reconnect`, and the gate rules in `outreach/mailbox_gate.py` then read the status this
module writes. This module changes the mailbox row only: held queue rows belong to M7-B2 and the
alert text to M7-B4.
"""

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from procrastinate.exceptions import AlreadyEnqueued
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.core.clock import now
from app.core.models import User
from app.core.permissions import Permission, PermissionDeniedError, has_permission
from app.mail.connection_contracts import (
    NOTIFY_MAILBOX_EVENT_TASK_NAME,
    MailboxEvent,
    MailboxEventPayload,
    delete_mailbox_token,
)
from app.outreach.mailboxes import (
    MailboxDisconnectedError,
    MailboxNotFoundError,
    disconnected_ids,
)
from app.outreach.models import Mailbox, MailboxConnectionStatus
from app.worker import app

logger = logging.getLogger(__name__)

Status = MailboxConnectionStatus

# Matches the `mailboxes.status_note` column (String(500)).
MAX_NOTE_LENGTH: Final = 500


class InvalidTransitionError(Exception):
    """The mailbox is not in a status from which this action is allowed."""


class MailboxInactiveError(Exception):
    """An approval was asked for a mailbox that is deactivated."""


class OwnerInactiveError(Exception):
    """An approval was asked for a mailbox whose owner is missing or inactive."""


class NoteInvalidError(Exception):
    """A reject or revoke has no reason, or a note is longer than the column allows."""


@dataclass(frozen=True)
class ApprovalView:
    """One mailbox with its owner, as the admin's approvals list shows it.

    Attributes:
        mailbox: The mailbox row.
        owner: The user who owns it, or None for a shared or ownerless mailbox.
    """

    mailbox: Mailbox
    owner: User | None


def _require(actor: User) -> None:
    """Re-check MANAGE_MAILBOXES inside the service (object-level defence, not only the route).

    Raises:
        PermissionDeniedError: the actor may not manage mailboxes.
    """
    if not has_permission(actor, Permission.MANAGE_MAILBOXES):
        raise PermissionDeniedError


def _clean_note(note: str | None, *, required: bool) -> str | None:
    """Trim a note; empty becomes None.

    Raises:
        NoteInvalidError: the note is required but empty, or longer than MAX_NOTE_LENGTH.
    """
    cleaned = (note or "").strip() or None
    if cleaned is None and required:
        raise NoteInvalidError
    if cleaned is not None and len(cleaned) > MAX_NOTE_LENGTH:
        raise NoteInvalidError
    return cleaned


def _lock_mailbox(db: Session, mailbox_id: uuid.UUID) -> Mailbox:
    """Load and row-lock the mailbox so two admins cannot decide it at the same time.

    Raises:
        MailboxNotFoundError: no mailbox has that id.
    """
    mailbox = db.scalars(select(Mailbox).where(Mailbox.id == mailbox_id).with_for_update()).first()
    if mailbox is None:
        raise MailboxNotFoundError
    return mailbox


def _view(db: Session, mailbox: Mailbox) -> ApprovalView:
    """Pair a mailbox with its owner."""
    owner = db.get(User, mailbox.owner_id) if mailbox.owner_id else None
    return ApprovalView(mailbox=mailbox, owner=owner)


def list_approvals(
    db: Session, actor: User, status: MailboxConnectionStatus = Status.PENDING_APPROVAL
) -> list[ApprovalView]:
    """Mailboxes in one connection status, oldest connection first (admin only).

    Defaults to the pending list the Approvals screen opens on.

    Raises:
        PermissionDeniedError: the actor may not manage mailboxes.
    """
    _require(actor)
    rows = db.execute(
        select(Mailbox, User)
        .outerjoin(User, User.id == Mailbox.owner_id)
        .where(Mailbox.connection_status == status)
        .order_by(Mailbox.connected_at.asc().nulls_last(), Mailbox.created_at.asc())
    ).all()
    return [ApprovalView(mailbox=mailbox, owner=owner) for mailbox, owner in rows]


def _event_lock(mailbox_id: uuid.UUID, event: MailboxEvent) -> str:
    """Queueing lock allowing one waiting alert per mailbox and event (same format as A4's)."""
    return f"mailbox_event:{mailbox_id}:{event}"


async def _defer_event(payload: MailboxEventPayload) -> None:
    """Queue the alert job by name; a job already waiting for the same event is enough."""
    try:
        await app.configure_task(
            name=NOTIFY_MAILBOX_EVENT_TASK_NAME,
            queueing_lock=_event_lock(payload.mailbox_id, payload.event),
        ).defer_async(
            mailbox_id=str(payload.mailbox_id),
            event=str(payload.event),
            actor_user_id=str(payload.actor_user_id) if payload.actor_user_id else None,
        )
    except AlreadyEnqueued:
        pass


def queue_mailbox_event(payload: MailboxEventPayload) -> None:
    """Queue `notifications.notify_mailbox_event` from synchronous code (ids only, no address).

    By name because `mail` may not import `notifications`; the task is registered by M7-B4 and a
    job queued before then simply waits. Opens the app's own connection because the API process
    does not hold one open (same approach as mail/tasks.py `queue_triage`). Never raises: the
    decision is already committed and an alert problem must not undo or fail it.
    """

    async def _run() -> None:
        async with app.open_async():
            await _defer_event(payload)

    try:
        asyncio.run(_run())
    except Exception:  # noqa: BLE001 - queueing is best effort after the commit, see docstring
        logger.warning("could not queue the mailbox alert for event %s", payload.event)


def _decide(
    db: Session,
    actor: User,
    mailbox_id: uuid.UUID,
    *,
    target: MailboxConnectionStatus,
    allowed_from: MailboxConnectionStatus,
    note: str | None,
    note_required: bool,
    action: AuditAction,
    event: MailboxEvent,
    ip_address: str | None,
) -> ApprovalView:
    """Shared body of approve, reject and revoke: validate, lock, change, delete token, audit.

    A repeat that finds the mailbox already in the target status changes nothing, writes no audit
    row and queues no alert, so a double click or retry is safe. Any other starting status is an
    invalid transition.

    Raises:
        PermissionDeniedError: the actor may not manage mailboxes.
        NoteInvalidError: the note is missing (reject, revoke) or too long.
        MailboxNotFoundError: no mailbox has that id.
        InvalidTransitionError: the mailbox is not in `allowed_from` (and not already `target`).
        MailboxDisconnectedError: approving a mailbox its owner disconnected.
        MailboxInactiveError, OwnerInactiveError: approving a deactivated mailbox or one whose
            owner is missing or inactive.
    """
    _require(actor)
    cleaned = _clean_note(note, required=note_required)
    mailbox = _lock_mailbox(db, mailbox_id)
    if mailbox.connection_status == target:
        return _view(db, mailbox)
    # Said before the generic transition error, so the admin learns what to do (T-665).
    if target == Status.APPROVED and disconnected_ids(db, [mailbox]):
        raise MailboxDisconnectedError
    if mailbox.connection_status != allowed_from:
        raise InvalidTransitionError
    view = _view(db, mailbox)
    if target == Status.APPROVED:
        # An approval nobody can use (no sender, nobody to tell) is refused rather than recorded.
        if not mailbox.is_active:
            raise MailboxInactiveError
        if view.owner is None or not view.owner.is_active:
            raise OwnerInactiveError

    previous = mailbox.connection_status
    mailbox.connection_status = target
    mailbox.approved_by_id = actor.id  # the admin who last decided, for any of the three actions
    mailbox.approved_at = now()
    mailbox.status_note = cleaned
    # A rejected or revoked mailbox can never send, so no usable Microsoft credential stays behind
    # (decision 2 of the M7-B3 plan; revoke is required by FR3).
    if target != Status.APPROVED:
        delete_mailbox_token(db, mailbox.id)
    db.flush()
    # Ids, statuses and whether a note was given; never the note text (free text may hold names).
    record(
        db,
        action=action,
        actor_user_id=actor.id,
        object_type="mailbox",
        object_id=str(mailbox.id),
        summary={"from": str(previous), "to": str(target), "note_given": cleaned is not None},
        ip_address=ip_address,
    )
    db.commit()
    queue_mailbox_event(
        MailboxEventPayload(mailbox_id=mailbox.id, event=event, actor_user_id=actor.id)
    )
    return view


def approve_mailbox(
    db: Session,
    actor: User,
    mailbox_id: uuid.UUID,
    note: str | None = None,
    *,
    ip_address: str | None = None,
) -> ApprovalView:
    """Approve a pending connection so its owner may use the mailbox for campaigns (admin only).

    Raises:
        See `_decide`.
    """
    return _decide(
        db,
        actor,
        mailbox_id,
        target=Status.APPROVED,
        allowed_from=Status.PENDING_APPROVAL,
        note=note,
        note_required=False,
        action=AuditAction.MAILBOX_APPROVED,
        event=MailboxEvent.APPROVED,
        ip_address=ip_address,
    )


def reject_mailbox(
    db: Session,
    actor: User,
    mailbox_id: uuid.UUID,
    note: str,
    *,
    ip_address: str | None = None,
) -> ApprovalView:
    """Refuse a pending connection with a reason and delete its stored token (admin only).

    Raises:
        See `_decide`.
    """
    return _decide(
        db,
        actor,
        mailbox_id,
        target=Status.REJECTED,
        allowed_from=Status.PENDING_APPROVAL,
        note=note,
        note_required=True,
        action=AuditAction.MAILBOX_REJECTED,
        event=MailboxEvent.REJECTED,
        ip_address=ip_address,
    )


def revoke_mailbox(
    db: Session,
    actor: User,
    mailbox_id: uuid.UUID,
    note: str,
    *,
    ip_address: str | None = None,
) -> ApprovalView:
    """Withdraw an approval with a reason: sending stops and the stored token is deleted.

    The send path itself refuses non-approved mailboxes (M7-B2); this only changes the status.

    Raises:
        See `_decide`.
    """
    return _decide(
        db,
        actor,
        mailbox_id,
        target=Status.REVOKED,
        allowed_from=Status.APPROVED,
        note=note,
        note_required=True,
        action=AuditAction.MAILBOX_REVOKED,
        event=MailboxEvent.REVOKED,
        ip_address=ip_address,
    )


def reset_on_reconnect(
    mailbox: Mailbox, *, is_admin: bool, user_id: uuid.UUID, at: datetime | None = None
) -> None:
    """Set the status after a (re)connection through Microsoft sign-in; called by M7-A7.

    An Admin's connection is approved at once (recorded as approved by that admin); a Rep's goes
    to `pending_approval`. Either way an earlier rejection or revocation, its approver, time and
    note are cleared, so a reconnect starts a fresh decision. Does not commit, audit or queue
    anything: the connect flow owns the transaction and the `mailbox.connected` audit event.

    Args:
        mailbox: The mailbox row being (re)connected.
        is_admin: True when the connecting user is an Admin.
        user_id: The connecting user.
        at: The decision time for an Admin's auto-approval; defaults to now.
    """
    mailbox.status_note = None
    if is_admin:
        mailbox.connection_status = Status.APPROVED
        mailbox.approved_by_id = user_id
        mailbox.approved_at = at or now()
    else:
        mailbox.connection_status = Status.PENDING_APPROVAL
        mailbox.approved_by_id = None
        mailbox.approved_at = None
