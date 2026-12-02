"""Tests of the `ignore_reasons` option of check_eligibility (M5-A7 decision 1).

Needed because the send path must let a campaign's own follow-ups through the 90-day cooling-off
(D-082) without weakening anything else: the option removes only the reasons it is given, the
default call is unchanged, and search and campaign creation (which never pass the option and use
the SQL twin) still treat a recently contacted person as ineligible. Real PostgreSQL, synthetic
leads, a fixed EligibilityContext.
"""

from datetime import UTC, datetime, timedelta

from factories.search import make_eligible_person
from sqlalchemy.orm import Session

from app.compliance.contracts import EligibilityContext, EligibilityReason
from app.compliance.eligibility import check_eligibility, eligible_person_ids

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
CTX = EligibilityContext(now=NOW, cooling_off_days=90)
COOLING_OFF = EligibilityReason.COOLING_OFF


def test_ignoring_cooling_off_drops_only_that_reason(db_session: Session) -> None:
    """A recently contacted person who also replied: cooling-off is dropped, replied stays."""
    person = make_eligible_person(
        db_session, last_contacted_at=NOW - timedelta(days=2), replied_at=NOW - timedelta(days=1)
    )

    result = check_eligibility(db_session, person, CTX, ignore_reasons=frozenset({COOLING_OFF}))

    assert result.reasons == (EligibilityReason.REPLIED,)


def test_a_person_blocked_only_by_cooling_off_is_eligible_when_it_is_ignored(
    db_session: Session,
) -> None:
    """The follow-up case: contacted 2 days ago by the same sequence, nothing else blocks."""
    person = make_eligible_person(db_session, last_contacted_at=NOW - timedelta(days=2))

    assert check_eligibility(db_session, person, CTX).reasons == (COOLING_OFF,)
    assert check_eligibility(
        db_session, person, CTX, ignore_reasons=frozenset({COOLING_OFF})
    ).eligible


def test_search_and_campaign_creation_still_exclude_a_recently_contacted_person(
    db_session: Session,
) -> None:
    """The bulk (SQL) twin has no option, so a cooling-off person stays out of eligible results."""
    person = make_eligible_person(db_session, last_contacted_at=NOW - timedelta(days=2))

    assert person.id not in eligible_person_ids(db_session, CTX)
    assert COOLING_OFF in check_eligibility(db_session, person, CTX).reasons


def test_an_empty_ignore_set_changes_nothing(db_session: Session) -> None:
    """Passing no reasons gives the same answer as the default call."""
    person = make_eligible_person(db_session, last_contacted_at=NOW - timedelta(days=2))

    assert check_eligibility(db_session, person, CTX, ignore_reasons=frozenset()) == (
        check_eligibility(db_session, person, CTX)
    )
