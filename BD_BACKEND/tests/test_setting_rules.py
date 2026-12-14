"""Tests of the shared bounds and cross-field rules for sending limits (T-361).

Needed because the admin's global limits and a rep's per-campaign override must reject the same
unacceptable values with the same field-level messages: exact range ends (960, 3-4, 1-7, 2-5,
45-120), the hourly ceiling that depends on the sending window, and a follow-up cadence that
breaks the minimum gap between emails. Pure rule tests need no database; the API checks run on
a real PostgreSQL with synthetic users and a real session cookie.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.core import make_user
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.campaigns.setting_rules import (
    BOUNDS,
    dynamic_max_hourly_cap,
    graceful_hourly_cap,
    validate_limit_rules,
)
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app
from app.outreach import campaign_settings, settings
from app.outreach.settings import SettingsValidationError

VALID: dict[str, object] = {
    "mailbox_daily_cap": 30,
    "mailbox_hourly_cap": 8,
    "person_contact_limit": 3,
    "min_gap_business_days": 1,
    "company_daily_cap": 2,
    "cooling_off_days": 90,
    "window_start": "09:00",
    "window_end": "17:00",
    "sequence_day_gaps": "0,3,7",
}


def _errors(**changes: object) -> dict[str, str]:
    """Field errors for the valid baseline with the given fields changed."""
    return validate_limit_rules({**VALID, **changes})


def test_the_baseline_is_valid() -> None:
    """The default limits produce no field errors."""
    assert _errors() == {}


@pytest.mark.parametrize(
    ("field", "low", "high"),
    [
        ("mailbox_daily_cap", 1, 960),
        ("person_contact_limit", 3, 4),
        ("min_gap_business_days", 1, 7),
        ("company_daily_cap", 2, 5),
        ("cooling_off_days", 45, 120),
    ],
)
def test_range_ends_are_accepted_and_one_beyond_is_refused(field: str, low: int, high: int) -> None:
    """Each range accepts both inclusive ends and refuses one below / above with its message."""
    # Keep the cross-field rules quiet so only the range itself is under test.
    quiet: dict[str, object] = {"mailbox_hourly_cap": 1, "sequence_day_gaps": "0,7,7"}
    for ok in (low, high):
        assert field not in _errors(**{**quiet, field: ok})
    for bad in (low - 1, high + 1):
        assert _errors(**{**quiet, field: bad})[field] == BOUNDS[field].message


def test_exact_messages_of_the_spec_are_used() -> None:
    """The user-facing texts match the approved wording."""
    assert (
        BOUNDS["mailbox_daily_cap"].message == "Maximum emails per day must be between 1 and 960."
    )
    assert BOUNDS["person_contact_limit"].message == (
        "Must be between 3 and 4 emails per contact in 30 days."
    )
    assert BOUNDS["min_gap_business_days"].message == "Must be between 1 and 7 working days."
    assert BOUNDS["company_daily_cap"].message == (
        "Must be between 2 and 5 contacts per company per day."
    )
    assert BOUNDS["cooling_off_days"].message == "Cooling period must be between 45 and 120 days."


@pytest.mark.parametrize("value", [True, "30", 3.5, None])
def test_non_integers_are_refused(value: object) -> None:
    """A bool, text, a decimal or null is not a whole number."""
    assert "mailbox_daily_cap" in _errors(mailbox_daily_cap=value)


def test_dynamic_hourly_ceiling_follows_the_window() -> None:
    """The ceiling is min(daily, ceil(960 / window hours)); the graceful cap is ceil(daily/hrs)."""
    eight_hours = 8 * 60
    assert graceful_hourly_cap(960, eight_hours) == 120
    assert graceful_hourly_cap(30, eight_hours) == 4
    assert dynamic_max_hourly_cap(960, eight_hours) == 120
    assert dynamic_max_hourly_cap(30, eight_hours) == 30
    assert dynamic_max_hourly_cap(960, 60) == 960
    assert dynamic_max_hourly_cap(960, 4 * 60) == 240


def test_hourly_cap_at_the_dynamic_ceiling_passes_and_one_above_fails() -> None:
    """With 960/day over 09:00-17:00 the hourly cap may be 120 but not 121."""
    assert "mailbox_hourly_cap" not in _errors(mailbox_daily_cap=960, mailbox_hourly_cap=120)
    message = _errors(mailbox_daily_cap=960, mailbox_hourly_cap=121)["mailbox_hourly_cap"]
    assert message == (
        "Unacceptable hourly limit: With a 8-hour sending window and 960/day ceiling, "
        "the maximum allowed hourly cap is 120/hr."
    )


def test_hourly_cap_above_the_daily_cap_is_refused() -> None:
    """The hourly cap can never exceed the daily cap."""
    assert "mailbox_hourly_cap" in _errors(mailbox_daily_cap=5, mailbox_hourly_cap=6)


@pytest.mark.parametrize(
    ("start", "end"),
    [("17:00", "09:00"), ("09:00", "09:59"), ("09:00", "09:00"), ("9:00", "17:00")],
)
def test_a_window_shorter_than_an_hour_or_badly_written_is_refused(start: str, end: str) -> None:
    """The window must be HH:MM and end at least 60 minutes after it starts."""
    errors = _errors(window_start=start, window_end=end)
    assert "window_start" in errors or "window_end" in errors


def test_exactly_sixty_minutes_is_a_valid_window() -> None:
    """A one-hour window is the shortest allowed."""
    assert _errors(window_start="09:00", window_end="10:00", mailbox_hourly_cap=8) == {}


def test_a_gap_below_the_minimum_names_the_steps() -> None:
    """ "0,1,3" with a 3-day minimum breaks at Step 1 to Step 2."""
    message = _errors(sequence_day_gaps="0,1,3", min_gap_business_days=3)["sequence_day_gaps"]
    assert message == (
        "Unacceptable sequence gap: Step 1 to Step 2 has a 1-day gap, which violates the "
        "minimum 3 days between emails to the same contact."
    )


def test_a_cadence_meeting_the_minimum_gap_passes() -> None:
    """ "0,3,7" is fine with a minimum of 3 days; "0,3,2" breaks at Step 2 to Step 3."""
    assert "sequence_day_gaps" not in _errors(sequence_day_gaps="0,3,7", min_gap_business_days=3)
    message = _errors(sequence_day_gaps="0,3,2", min_gap_business_days=3)["sequence_day_gaps"]
    assert "Step 2 to Step 3 has a 2-day gap" in message


def test_step_count_must_match_the_contact_limit() -> None:
    """4 contacts accept 0,3,7,9 and refuse 0,3,7 / 0,3,7,9,12; 3 contacts the reverse."""
    four = {"person_contact_limit": 4}
    assert "sequence_day_gaps" not in _errors(**four, sequence_day_gaps="0,3,7,9")
    for bad in ("0,3,7", "0,3,7,9,12"):
        assert _errors(**four, sequence_day_gaps=bad)["sequence_day_gaps"] == (
            "Sequence schedule must have exactly 4 steps to match 'Maximum emails to one "
            "contact in 30 days' (e.g., 0,3,7,9)."
        )
    assert "sequence_day_gaps" not in _errors(sequence_day_gaps="0,3,7")
    assert _errors(sequence_day_gaps="0,3,7,9")["sequence_day_gaps"] == (
        "Sequence schedule must have exactly 3 steps to match 'Maximum emails to one "
        "contact in 30 days' (e.g., 0,3,7)."
    )


def test_a_four_step_gap_below_the_minimum_is_refused() -> None:
    """Every follow-up wait of a 4-step schedule is checked against the minimum gap."""
    message = _errors(person_contact_limit=4, min_gap_business_days=3, sequence_day_gaps="0,3,7,2")[
        "sequence_day_gaps"
    ]
    assert "Step 3 to Step 4 has a 2-day gap" in message


def test_a_malformed_cadence_is_refused() -> None:
    """The format rule still applies (first value 0, whole numbers, three steps)."""
    assert "sequence_day_gaps" in _errors(sequence_day_gaps="1,3,7")


def test_messages_never_echo_the_input() -> None:
    """Field errors are fixed texts: a distinctive bad value does not appear in them."""
    errors = _errors(mailbox_daily_cap=987654, sequence_day_gaps="0,1,x987")
    assert "987654" not in " ".join(errors.values())
    assert "x987" not in " ".join(errors.values())


# --- service and API level ---


def test_override_validation_reports_errors_under_the_override_keys(db_session: Session) -> None:
    """A rep's override with an unreachable hourly cap raises field errors keyed "max_per_hour"."""
    limits = settings.read_sending_limits(db_session)
    with pytest.raises(SettingsValidationError) as raised:
        campaign_settings.normalise_custom_settings(
            limits, {"max_per_day": 960, "max_per_hour": 500, "sequence_day_gaps": "0,1,3"}
        )
    assert "max_per_hour" in raised.value.field_errors
    # The cadence is checked against the global minimum gap (1 day), so "0,1,3" is allowed.
    assert "sequence_day_gaps" not in raised.value.field_errors


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User) -> TestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(session, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def test_admin_put_returns_422_with_field_errors_and_saves_nothing(
    db_session: Session, app: FastAPI
) -> None:
    """Out-of-range values answer 422 with a message per offending field."""
    client = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))
    current = client.get("/sending/limits").json()
    body = {
        "values": {**current["values"], "mailbox_daily_cap": 961, "cooling_off_days": 10},
        "versions": current["versions"],
    }
    response = client.put("/sending/limits", json=body)
    assert response.status_code == 422
    errors = response.json()["field_errors"]
    assert errors["mailbox_daily_cap"] == BOUNDS["mailbox_daily_cap"].message
    assert errors["cooling_off_days"] == BOUNDS["cooling_off_days"].message
    assert client.get("/sending/limits").json()["values"]["mailbox_daily_cap"] == 30


def test_limits_response_exposes_the_bounds(db_session: Session, app: FastAPI) -> None:
    """The admin form reads its ranges from the server, so both sides stay in sync."""
    client = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))
    bounds = client.get("/sending/limits").json()["bounds"]
    assert bounds["mailbox_daily_cap"] == {"minimum": 1, "maximum": 960}
    assert bounds["cooling_off_days"] == {"minimum": 45, "maximum": 120}


def test_sending_defaults_expose_bounds_and_global_rule_values(
    db_session: Session, app: FastAPI
) -> None:
    """The campaign form gets the ranges plus the global minimum gap and contact limit."""
    client = _client(db_session, app, make_user(db_session))
    body = client.get("/campaigns/sending-defaults").json()
    assert body["bounds"]["company_daily_cap"] == {"minimum": 2, "maximum": 5}
    assert body["min_gap_business_days"] == 1
    assert body["person_contact_limit"] == 3
