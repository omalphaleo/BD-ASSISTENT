"""Tests for meeting-duration phrases and honorific names in app.ai.validators (T-306).

Needed because "Would a 15-minute call be useful?" must never count as an unsourced number and a
lead stored as "Mr. Nagaraj -" must match the greeting "Hi Mr. Nagaraj,"; stats, percentages and
client counts must still be flagged. Pure text checks on synthetic emails; no database is used.
"""

from dataclasses import replace

from factories.ai import CLEAN_AI_SECTIONS, DEFAULT_LEAD, make_email

from app.ai import validators
from app.ai.contracts import CheckStatus


def _claims(ai_sections: dict[str, str]):
    """Run check 5 on a first email whose AI sections are replaced by `ai_sections`."""
    email = make_email(1, ai_sections=ai_sections)
    return validators.check_supported_claims(email, DEFAULT_LEAD, [])


def test_fixed_call_to_action_with_15_minute_passes_claims_check() -> None:
    """The default fixed call to action holds "15-minute"; check 5 passes with no failures."""
    email = make_email(1)
    assert "15-minute" in email.body

    outcome = validators.check_supported_claims(email, DEFAULT_LEAD, [])

    assert outcome.status == CheckStatus.PASSED
    assert outcome.message == ""


def test_ai_written_15_minute_call_passes_claims_check() -> None:
    """An AI section that offers a "15-minute call" or "15-20 minutes" is not an unsourced number."""
    sections = dict(CLEAN_AI_SECTIONS[1])
    sections["relevance"] += " Could we set up a 15-minute call, or 15-20 minutes next week?"

    assert _claims(sections).status == CheckStatus.PASSED


def test_unsourced_stat_and_client_count_still_fail_claims_check() -> None:
    """ "45%" and "200 enterprise clients" are still unsourced claims even beside a duration."""
    sections = dict(CLEAN_AI_SECTIONS[1])
    sections["relevance"] += (
        " We delivered a 45 increase for 200 enterprise clients in a 15-minute call."
    )

    outcome = _claims(sections)

    assert outcome.status == CheckStatus.WARNING
    assert "Unsourced number: 45" in outcome.message
    assert "Unsourced number: 200" in outcome.message
    assert "Unsourced number: 15" not in outcome.message


def test_honorific_name_with_trailing_hyphen_matches_greeting() -> None:
    """Lead "Mr. Nagaraj -" with greeting "Hi Mr. Nagaraj," passes the identity check."""
    lead = replace(DEFAULT_LEAD, first_name="Mr. Nagaraj -")
    email = make_email(1, lead=lead, body="Hi Mr. Nagaraj,\n\nA short note.")

    outcome = validators.check_lead_identity(email, lead)

    assert outcome.status == CheckStatus.PASSED, outcome.message


def test_repeated_greeting_for_this_lead_passes_but_another_name_fails() -> None:
    """ "Hi Mr. Nagaraj" in an AI section is this lead; "Hi Mr. Rao" is someone else."""
    lead = replace(DEFAULT_LEAD, first_name="Mr. Nagaraj -")
    same = make_email(
        1,
        lead=lead,
        ai_sections={"opening": "Hi Mr. Nagaraj, hope you are well.", "relevance": "Text."},
        body="Hi Mr. Nagaraj,\n\nHope you are well.",
    )
    other = make_email(
        1,
        lead=lead,
        ai_sections={"opening": "Hi Mr. Rao, hope you are well.", "relevance": "Text."},
        body="Hi Mr. Nagaraj,\n\nHope you are well.",
    )

    assert validators.check_lead_identity(same, lead).status == CheckStatus.PASSED
    failed = validators.check_lead_identity(other, lead)
    assert failed.status == CheckStatus.WARNING
    assert "Hi Mr. Rao" in failed.message


def test_wrong_greeting_name_still_fails() -> None:
    """A greeting that names a different person is still a Fail after name normalisation."""
    lead = replace(DEFAULT_LEAD, first_name="Dr. Asha")
    email = make_email(1, lead=lead, body="Hi Priya,\n\nAsha is not here.")

    outcome = validators.check_lead_identity(email, lead)

    assert outcome.status == CheckStatus.WARNING
    assert "greeting" in outcome.message
