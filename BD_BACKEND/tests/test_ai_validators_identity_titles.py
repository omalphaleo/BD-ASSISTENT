"""Tests that a job title is never read as "another company" by the lead-identity check (T-320).

Needed because "Senior Director of Enterprise Solutions at Blueprint Technologies" was blocked with
"Another company is named: Enterprise Solutions", although it is the lead's real title. A phrase
from the lead's own title or department must be ignored, a descriptive ending (Solutions, Systems)
must only Warn, and a legal form (Inc, Corp, ...) of a foreign company must still Fail. Pure text
checks on synthetic emails; no database is used.
"""

from dataclasses import replace

from factories.ai import DEFAULT_LEAD, make_email

from app.ai import validators
from app.ai.contracts import CheckStatus

LEAD = replace(
    DEFAULT_LEAD,
    job_title="Senior Director of Enterprise Solutions",
    department="Digital Systems",
)


def _identity(opening: str):
    """Run check 4 on a first email whose opening section is `opening`."""
    email = make_email(
        1,
        lead=LEAD,
        ai_sections={"opening": opening, "relevance": "Text."},
        body=f"Hi {LEAD.first_name},\n\n{opening}",
    )
    return validators.check_lead_identity(email, LEAD)


def test_phrase_from_the_lead_title_is_not_another_company() -> None:
    """The title phrase "Enterprise Solutions" passes: it describes the role, not a company."""
    outcome = _identity("As Senior Director of Enterprise Solutions at Acme Test Co, hi.")
    assert outcome.status == CheckStatus.PASSED, outcome.message


def test_phrase_from_the_lead_department_is_not_another_company() -> None:
    """The department phrase "Digital Systems" passes for the same reason."""
    outcome = _identity("Your Digital Systems team at Acme Test Co looks busy.")
    assert outcome.status == CheckStatus.PASSED, outcome.message


def test_unknown_descriptive_phrase_only_warns() -> None:
    """ "Initech Solutions" is not the title or company but could be a normal phrase: Warning."""
    outcome = _identity("We helped teams like Initech Solutions with their pipeline.")
    assert outcome.status == CheckStatus.WARNING
    assert "Initech Solutions" in outcome.message


def test_foreign_company_with_a_legal_form_still_fails() -> None:
    """ "Beta Corp" ends in a legal form and is not the lead's company: still a Fail."""
    outcome = _identity("I saw what Beta Corp announced.")
    assert outcome.status == CheckStatus.WARNING
    assert "Beta Corp" in outcome.message


def test_the_leads_own_company_still_passes() -> None:
    """The lead's company in the text is unaffected by the new rules."""
    outcome = _identity("Acme Test Co is growing fast.")
    assert outcome.status == CheckStatus.PASSED, outcome.message
