"""Sequence cadence parsing and the create-time hook for per-campaign setting overrides (T-358).

Needed so one pure module owns the "0,3,7" cadence format (the admin's global default and a
rep's per-campaign override both use it) and so campaign creation can store a rep's custom
sending settings without campaigns importing the higher outreach layer. outreach.settings and
outreach.campaign_settings call parse_sequence_day_gaps(); campaigns.services calls
apply_override_at_creation(), which outreach registers at import time (dependency inversion).
"""

import re
from collections.abc import Callable, Mapping
from itertools import accumulate
from typing import TYPE_CHECKING, Final

from sqlalchemy.orm import Session

if TYPE_CHECKING:  # type-only imports keep this module free of runtime dependencies
    from app.campaigns.models import Campaign
    from app.core.models import User

# A sequence has 3 or 4 emails, matching "maximum emails to one contact in 30 days" (T-362).
ALLOWED_STEP_COUNTS: Final = (3, 4)
DEFAULT_SEQUENCE_DAY_GAPS: Final = "0,3,7"
# Digits only, comma separated: rejects signs, spaces, decimals and empty items up front.
GAPS_FORMAT: Final = re.compile(r"^\d+(,\d+)*$")
MAX_GAP_DAYS: Final = 60  # a follow-up more than two months out is a typo, not a plan
MAX_OVERRIDE_REASON_LENGTH: Final = 1000


class InvalidSequenceDayGapsError(ValueError):
    """The cadence text breaks a rule. The message is a fixed text that never echoes the input."""


class InvalidCustomSettingsError(Exception):
    """Custom settings sent with a new campaign break a rule. `problems` are fixed texts.

    `field_errors` maps each offending override key (e.g. "max_per_hour") to its message.
    """

    def __init__(self, problems: list[str], field_errors: Mapping[str, str] | None = None) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems
        self.field_errors = dict(field_errors or {})


def parse_sequence_day_gaps(raw: str, *, check_count: bool = True) -> list[int]:
    """Parse a cadence such as "0,3,7" into relative gaps [0, 3, 7].

    Each value is the number of days to wait after the previous step; the first is always 0
    (step 1 goes out on launch day) and the others are at least 1.

    Args:
        check_count: Require 3 or 4 values. Callers that compare the count with the contact
            limit themselves (setting_rules) pass False to get their own exact message.

    Raises:
        InvalidSequenceDayGapsError: Not comma-separated whole numbers, a count other than 3 or 4
            (when checked), the first is not 0, a later one is below 1, or one is above
            MAX_GAP_DAYS.
    """
    if not isinstance(raw, str) or not GAPS_FORMAT.match(raw):
        raise InvalidSequenceDayGapsError("sequence_day_gaps must be whole numbers like 0,3,7")
    gaps = [int(part) for part in raw.split(",")]
    if check_count and len(gaps) not in ALLOWED_STEP_COUNTS:
        raise InvalidSequenceDayGapsError("sequence_day_gaps must have 3 or 4 values, one per step")
    if gaps[0] != 0:
        raise InvalidSequenceDayGapsError("the first sequence_day_gaps value must be 0")
    if any(gap < 1 for gap in gaps[1:]):
        raise InvalidSequenceDayGapsError("follow-up gaps in sequence_day_gaps must be at least 1")
    if any(gap > MAX_GAP_DAYS for gap in gaps):
        raise InvalidSequenceDayGapsError(f"a gap must not exceed {MAX_GAP_DAYS} days")
    return gaps


def cumulative_day_offsets(gaps: list[int]) -> list[int]:
    """Days from launch for each step: [0, 3, 7] becomes [0, 3, 10]."""
    return list(accumulate(gaps))


# Receives (db, actor, campaign, custom_settings, reason) right after a campaign is created and
# validates, stores and announces the override. Registered by outreach.campaign_settings.
OverrideApplier = Callable[[Session, "User", "Campaign", Mapping[str, object], str | None], None]
_applier: OverrideApplier | None = None


def register_override_applier(applier: OverrideApplier) -> None:
    """Called once by outreach.campaign_settings so campaigns can reach it without importing it."""
    global _applier
    _applier = applier


def apply_override_at_creation(
    db: Session,
    actor: "User",
    campaign: "Campaign",
    custom_settings: Mapping[str, object],
    reason: str | None,
) -> None:
    """Store a rep's custom settings on a just-created campaign (pending admin approval).

    Raises:
        RuntimeError: outreach.campaign_settings was never imported (an app wiring mistake).
        InvalidCustomSettingsError: A custom value is out of range or the cadence is malformed.
    """
    if _applier is None:
        raise RuntimeError("no campaign settings override handler is registered")
    _applier(db, actor, campaign, custom_settings, reason)


__all__ = [
    "DEFAULT_SEQUENCE_DAY_GAPS",
    "InvalidCustomSettingsError",
    "InvalidSequenceDayGapsError",
    "apply_override_at_creation",
    "cumulative_day_offsets",
    "parse_sequence_day_gaps",
    "register_override_applier",
]
