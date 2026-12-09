"""Tests for the eight text checks of app.ai.validators, driven by JSON fixture cases (M4-A3).

Needed because each automatic check (Q-CONTENT-09, checks 1 to 8) must have at least one passing
and one failing case, and the Warn-versus-Fail split of the approved plan must hold. The cases
live in tests/fixtures/validators/cases.json and are built from a clean synthetic email, so each
case states only what differs. No database is used here; check 9 and the aggregate are tested in
test_ai_validators_run.py. Also guards that the module stays free of logging and upward imports.
"""

import ast
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from factories.ai import (
    CLEAN_AI_SECTIONS,
    CLEAN_SUBJECT,
    DEFAULT_LEAD,
    make_email,
    structure_spec,
)

from app.ai import validators
from app.ai.contracts import CheckOutcome, CheckStatus, DraftedEmail, ValidatorCheck

FIXTURE_FILE = Path(__file__).parent / "fixtures" / "validators" / "cases.json"
VALIDATORS_FILE = Path(__file__).resolve().parent.parent / "app" / "ai" / "validators.py"
CASES: list[dict[str, Any]] = json.loads(FIXTURE_FILE.read_text(encoding="utf-8"))
DEFAULT_BANNED = ("guarantee", "100%")
TEXT_CHECKS = [check for check in ValidatorCheck if check != ValidatorCheck.OPT_OUT_AND_ELIGIBILITY]


def _expand(value: str) -> str:
    """Expand the fixture shorthand '@repeat <word> <n>' into n repeated words."""
    if value.startswith("@repeat "):
        _, word, count = value.split()
        return " ".join([word] * int(count))
    return value


def _build_email(case: dict[str, Any]) -> DraftedEmail:
    """Build the case's email from the clean one plus the fixture's changes."""
    step = case.get("step", 1)
    sections = dict(CLEAN_AI_SECTIONS[step])
    for name, value in case.get("ai_sections_set", {}).items():
        sections[name] = _expand(value)
    clean_body = make_email(step, ai_sections=sections).body
    for old, new in case.get("body_replace", []):
        clean_body = clean_body.replace(old, new)
    clean_body += case.get("body_append", "")
    return make_email(
        step,
        subject=_expand(case.get("subject", CLEAN_SUBJECT)),
        ai_sections=sections,
        body=clean_body,
    )


def _run_check(check: ValidatorCheck, case: dict[str, Any]) -> CheckOutcome:
    """Run one check function on the case's email."""
    email = _build_email(case)
    structure = structure_spec(email.step)
    banned = case.get("banned_words", DEFAULT_BANNED)
    knowledge = case.get("knowledge_bodies", [])
    runners: dict[ValidatorCheck, Callable[[], CheckOutcome]] = {
        ValidatorCheck.REQUIRED_SECTIONS: lambda: validators.check_required_sections(
            email, structure
        ),
        ValidatorCheck.LENGTH_LIMITS: lambda: validators.check_length_limits(email, structure),
        ValidatorCheck.NO_PLACEHOLDERS: lambda: validators.check_no_placeholders(email),
        ValidatorCheck.LEAD_IDENTITY: lambda: validators.check_lead_identity(email, DEFAULT_LEAD),
        ValidatorCheck.SUPPORTED_CLAIMS: lambda: validators.check_supported_claims(
            email, DEFAULT_LEAD, knowledge
        ),
        ValidatorCheck.OFFERINGS_AND_BANNED_PHRASES: lambda: (
            validators.check_offerings_and_banned_phrases(email, banned)
        ),
        ValidatorCheck.NO_LINKS_OR_ATTACHMENTS: lambda: validators.check_no_links_or_attachments(
            email
        ),
        ValidatorCheck.FORMATTING: lambda: validators.check_formatting(email),
    }
    return runners[check]()


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_fixture_case(case: dict[str, Any]) -> None:
    """Each fixture case gives the expected status for its check, naming the finding."""
    check = ValidatorCheck(case["check"])

    outcome = _run_check(check, case)

    assert outcome.check == check
    assert outcome.status == CheckStatus(case["expect"]), outcome.message
    if case["expect"] == "passed":
        assert outcome.message == ""
    if "contains" in case:
        assert case["contains"] in outcome.message


def test_every_text_check_has_a_passing_and_a_failing_fixture() -> None:
    """Checks 1 to 8 each have at least one passing case and one failing or warning case."""
    for check in TEXT_CHECKS:
        statuses = {case["expect"] for case in CASES if case["check"] == check.value}
        assert "passed" in statuses, check
        assert statuses & {"failed", "warning"}, check


@pytest.mark.parametrize("step", [1, 2, 3])
def test_clean_email_passes_every_text_check_at_every_step(step: int) -> None:
    """The clean synthetic email of each step passes all eight text checks (baseline sanity)."""
    for check in TEXT_CHECKS:
        outcome = _run_check(check, {"step": step})
        assert outcome.status == CheckStatus.PASSED, (check, outcome.message)


def test_warn_versus_fail_split_matches_the_approved_plan() -> None:
    """Only checks 1 and 9 can fail; findings of checks 2 to 8 (subject limit...) warn."""
    by_id = {case["id"]: case for case in CASES}
    warn_cases = [
        "length-warn-first-email-too-short",
        "length-warn-first-email-too-long",
        "length-warn-follow-up-1-too-long",
        "formatting-warn-all-caps-word",
        "formatting-warn-two-exclamation-marks",
    ]
    # Findings of checks 2 to 8 are ignorable, so they are shown as Warnings, never Fail.
    demoted_cases = [
        "length-fail-subject-over-60",
        "placeholders-fail-braces",
        "identity-fail-other-company",
        "claims-fail-case-study",
        "offerings-fail-banned-word",
        "links-fail-url",
    ]
    assert all(by_id[i]["expect"] == "warning" for i in warn_cases + demoted_cases)
    assert by_id["sections-fail-footer-changed"]["expect"] == "failed"


def test_a_failure_outranks_a_warning_in_one_check() -> None:
    """A subject over 60 characters plus a short body is one Warning listing both findings."""
    short = make_email(
        subject=" ".join(["a"] * 31), ai_sections={"opening": "Hi.", "relevance": "Short."}
    )

    outcome = validators.check_length_limits(short, structure_spec(1))

    assert outcome.status == CheckStatus.WARNING
    assert "61 characters" in outcome.message and "at least 80" in outcome.message


def test_an_optional_section_may_be_missing_but_a_required_one_may_not() -> None:
    """Without the optional proof point the first email still passes check 1."""
    email = make_email(1)
    assert "proof_point" not in email.ai_sections

    outcome = validators.check_required_sections(email, structure_spec(1))

    assert outcome.status == CheckStatus.PASSED


def test_nine_checks_in_the_contract_have_a_function_each() -> None:
    """validators.py defines one public check function for each of the nine checks."""
    # Only functions defined here: validators.py also imports compliance's check_eligibility.
    names = [
        name
        for name, member in vars(validators).items()
        if name.startswith("check_") and getattr(member, "__module__", None) == validators.__name__
    ]
    assert len(names) == len(list(ValidatorCheck)) == 9


def test_validators_module_does_not_log_or_import_upward() -> None:
    """validators.py never logs (no lead data can leak) and imports no campaigns or provider SDK."""
    tree = ast.parse(VALIDATORS_FILE.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)

    assert not any(m.startswith(("app.campaigns", "google", "logging")) for m in imported)
    assert "print" not in {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
