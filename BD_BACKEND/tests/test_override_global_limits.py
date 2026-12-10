"""Tests that a campaign's follow-up schedule is checked against the Admin's global limits (T-364).

Needed because a rep cannot change "maximum emails to one contact in 30 days" or "minimum days
between emails": the override's step count and waits must follow whatever the Admin set. Runs on
a real PostgreSQL with synthetic users; no network is used.
"""

import pytest
from factories.core import make_user
from sqlalchemy.orm import Session

from app.core.models import UserRole
from app.outreach import campaign_settings, settings
from app.outreach.settings import SettingsValidationError


def _set_global(db: Session, **changes: object) -> None:
    """Save the global limits with the given changes (4 contacts need a 4-step schedule)."""
    admin = make_user(db, role=UserRole.ADMIN)
    state = settings.get_limits(db, admin)
    values = {f: getattr(state.limits, f) for f in settings.LIMIT_FIELDS} | changes
    settings.update_limits(db, admin, values, state.versions, confirm_conflicts=True)


def _override(db: Session, gaps: str) -> dict[str, object]:
    """Validate an override that only changes the follow-up schedule."""
    limits = settings.read_sending_limits(db)
    return campaign_settings.normalise_custom_settings(limits, {"sequence_day_gaps": gaps})


def test_global_three_accepts_three_steps_and_rejects_four(db_session: Session) -> None:
    """Global limit 3: 0,3,7 and 0,4,9 pass; 0,3,7,9 is refused naming the Admin's limit."""
    assert _override(db_session, "0,3,7")["sequence_day_gaps"] == "0,3,7"
    assert _override(db_session, "0,4,9")["sequence_day_gaps"] == "0,4,9"
    with pytest.raises(SettingsValidationError) as raised:
        _override(db_session, "0,3,7,9")
    assert raised.value.field_errors["sequence_day_gaps"] == (
        "The Admin's global limit is 3 emails per contact in 30 days, so the follow-up "
        "schedule must have exactly 3 steps (e.g., 0,3,7)."
    )


def test_global_four_accepts_four_steps_and_rejects_three(db_session: Session) -> None:
    """Global limit 4: 0,3,7,9 passes; 0,3,7 and 5 steps are refused."""
    _set_global(db_session, person_contact_limit=4, sequence_day_gaps="0,3,7,9")
    assert _override(db_session, "0,3,7,9")["sequence_day_gaps"] == "0,3,7,9"
    for bad in ("0,3,7", "0,3,7,9,12"):
        with pytest.raises(SettingsValidationError) as raised:
            _override(db_session, bad)
        assert "exactly 4 steps" in raised.value.field_errors["sequence_day_gaps"]


def test_a_wait_below_the_global_minimum_is_refused(db_session: Session) -> None:
    """With a global minimum of 3 days, 0,2,7 is refused and 0,3,7 passes."""
    _set_global(db_session, min_gap_business_days=3)
    assert _override(db_session, "0,3,7")["sequence_day_gaps"] == "0,3,7"
    with pytest.raises(SettingsValidationError) as raised:
        _override(db_session, "0,2,7")
    assert "Admin's global minimum of 3 days" in raised.value.field_errors["sequence_day_gaps"]


def test_rep_can_raise_the_contact_limit_with_a_four_step_schedule(db_session: Session) -> None:
    """Global 3, override 4 with 0,3,7,9: accepted (then it awaits Admin approval)."""
    limits = settings.read_sending_limits(db_session)
    merged = campaign_settings.normalise_custom_settings(
        limits, {"max_emails_per_contact_30d": 4, "sequence_day_gaps": "0,3,7,9"}
    )
    assert merged["max_emails_per_contact_30d"] == 4
    assert merged["sequence_day_gaps"] == "0,3,7,9"


def test_override_of_four_with_three_steps_is_a_mismatch(db_session: Session) -> None:
    """Override 4 with 0,3,7 is refused with the step-count message, not the Admin wording."""
    limits = settings.read_sending_limits(db_session)
    with pytest.raises(SettingsValidationError) as raised:
        campaign_settings.normalise_custom_settings(
            limits, {"max_emails_per_contact_30d": 4, "sequence_day_gaps": "0,3,7"}
        )
    assert raised.value.field_errors["sequence_day_gaps"] == (
        "Sequence schedule must have exactly 4 steps to match 'Maximum emails to one contact "
        "in 30 days' (e.g., 0,3,7,9)."
    )


@pytest.mark.parametrize("value", [2, 5])
def test_override_contact_limit_outside_three_to_four_is_refused(
    db_session: Session, value: int
) -> None:
    """2 and 5 are out of bounds and reported under the override key."""
    limits = settings.read_sending_limits(db_session)
    with pytest.raises(SettingsValidationError) as raised:
        campaign_settings.normalise_custom_settings(limits, {"max_emails_per_contact_30d": value})
    assert raised.value.field_errors["max_emails_per_contact_30d"] == (
        "Must be between 3 and 4 emails per contact in 30 days."
    )
