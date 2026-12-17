"""Shared vocabulary of the sending queue: why a message waits and how a send attempt ends.

Needed so the scheduler, the send pipeline, the API schemas and the Outbox screen all use the
same machine-readable words instead of free text. Names only: the planning and limit types stay
in the tasks that own them. Frozen after M5-A0.
"""

from enum import StrEnum


class DeferReason(StrEnum):
    """Why a message was held back and tried again in a later slot (D-082, D-083)."""

    DAILY_CAP = "daily_cap"  # mailbox reached its emails-per-day limit
    HOURLY_CAP = "hourly_cap"  # mailbox reached its emails-per-rolling-hour limit
    COMPANY_CAP = "company_cap"  # too many people at the same company contacted today
    CONTACT_LIMIT = "contact_limit"  # person already received the maximum in 30 days
    MIN_GAP = "min_gap"  # minimum business days since the last email not yet reached
    OUTSIDE_WINDOW = "outside_window"  # outside Monday to Friday sending hours (prospect zone)
    # The mailbox is not approved (pending, rejected, revoked, not connected); M7-B2, D8. Waits
    # for an Admin to approve it again or the rep to pick another mailbox.
    MAILBOX_NOT_APPROVED = "mailbox_not_approved"


class SendOutcome(StrEnum):
    """How one send attempt of an outreach message ended."""

    SENT = "sent"
    DEFERRED = "deferred"  # a limit or the window applies; a DeferReason is recorded
    CANCELLED = "cancelled"  # person no longer eligible, so the remaining steps stop (D-082)
    RETRY_SCHEDULED = "retry_scheduled"  # technical failure, retried after 30 min, 4 h or 20 h
    FAILED = "failed"  # retries used up (D-097); the rep is notified
