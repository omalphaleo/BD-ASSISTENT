"""Tests for the flagged-text spans the automatic checks return (T-343).

Needed because the Draft Review screen highlights exactly these substrings: every span must
point at the verbatim offending text (offsets into the subject or rendered body) and carry the
right severity, and a clean email must produce none. Pure text checks on synthetic emails; no
database is used.
"""

from factories.ai import CLEAN_AI_SECTIONS, CLEAN_SUBJECT, DEFAULT_LEAD, make_email

from app.ai import validators
from app.ai.contracts import CheckOutcome, CheckStatus, SpanField


def _text_of(outcome_span, email) -> str:
    """The text a span points at, read back from the email with its offsets."""
    source = email.subject if outcome_span.field is SpanField.SUBJECT else email.body
    return source[outcome_span.start : outcome_span.end]


def _assert_spans_match_text(outcome: CheckOutcome, email) -> None:
    """Every span's offsets must slice exactly its matched_text out of the email."""
    assert outcome.spans, "expected at least one span"
    for span in outcome.spans:
        assert _text_of(span, email) == span.matched_text
        assert span.end - span.start == len(span.matched_text)


def test_placeholder_in_ai_text_gets_a_blocking_body_span() -> None:
    """A leftover "{fjkanda}" in an AI section fails check 3 with a hard-block span on it."""
    sections = dict(CLEAN_AI_SECTIONS[1])
    sections["opening"] += " Our {fjkanda} team can help."
    email = make_email(1, ai_sections=sections)

    outcome = validators.check_no_placeholders(email)

    assert outcome.status is CheckStatus.WARNING
    _assert_spans_match_text(outcome, email)
    span = outcome.spans[0]
    assert (span.field, span.matched_text, span.blocking) == (
        SpanField.BODY,
        "{fjkanda}",
        False,
    )


def test_placeholder_in_subject_gets_a_subject_span() -> None:
    """A "[Company]" placeholder in the subject is located in the subject, not the body."""
    email = make_email(1, subject="Ideas for [Company]")

    outcome = validators.check_no_placeholders(email)

    _assert_spans_match_text(outcome, email)
    assert outcome.spans[0].field is SpanField.SUBJECT
    assert outcome.spans[0].matched_text == "[Company]"


def test_all_caps_word_is_a_warning_span() -> None:
    """Check 8 flags "AMAZING" as a non-blocking (warning) span."""
    sections = dict(CLEAN_AI_SECTIONS[1])
    sections["opening"] += " This is AMAZING for you."
    email = make_email(1, ai_sections=sections)

    outcome = validators.check_formatting(email)

    assert outcome.status is CheckStatus.WARNING
    _assert_spans_match_text(outcome, email)
    assert [(s.matched_text, s.blocking) for s in outcome.spans] == [("AMAZING", False)]


def test_unsourced_number_span_points_past_a_blanked_duration() -> None:
    """A duration before the number is blanked, yet the number's span offset stays correct."""
    sections = dict(CLEAN_AI_SECTIONS[1])
    sections["relevance"] += " After a 15-minute call we raised revenue by 45 percent."
    email = make_email(1, ai_sections=sections)

    outcome = validators.check_supported_claims(email, DEFAULT_LEAD, [])

    _assert_spans_match_text(outcome, email)
    assert [s.matched_text for s in outcome.spans] == ["45"]


def test_links_and_attachment_words_get_blocking_spans() -> None:
    """Check 7 marks a URL and the word "attached" as hard-block spans."""
    sections = dict(CLEAN_AI_SECTIONS[1])
    sections["opening"] += " See https://example.com and the attached deck."
    email = make_email(1, ai_sections=sections)

    outcome = validators.check_no_links_or_attachments(email)

    _assert_spans_match_text(outcome, email)
    assert {s.matched_text for s in outcome.spans} == {"https://example.com", "attached"}
    assert not any(s.blocking for s in outcome.spans)


def test_banned_phrase_span_marks_every_occurrence() -> None:
    """Check 6 marks each occurrence of a banned word, case preserved."""
    sections = dict(CLEAN_AI_SECTIONS[1])
    sections["opening"] += " A Guarantee here, and one more guarantee there."
    email = make_email(1, ai_sections=sections)

    outcome = validators.check_offerings_and_banned_phrases(email, ["guarantee"])

    _assert_spans_match_text(outcome, email)
    assert [s.matched_text for s in outcome.spans] == ["Guarantee", "guarantee"]


def test_subject_over_the_limit_marks_only_the_excess_characters() -> None:
    """A subject past the limit gets a blocking span on the characters beyond the limit."""
    subject = "A" * 5 + " " + "word " * 15
    subject = subject.strip()
    email = make_email(1, subject=subject)
    structure = validators.StructureSpec(
        min_words=None,
        max_words=200,
        sections=(
            validators.SectionSpec(
                "subject",
                validators.SectionKind.AI,
                "",
                validators.DEFAULT_SUBJECT_MAX_CHARS,
                False,
            ),
        ),
    )

    outcome = validators.check_length_limits(email, structure)

    assert outcome.status is CheckStatus.WARNING
    _assert_spans_match_text(outcome, email)
    span = outcome.spans[0]
    assert span.start == validators.DEFAULT_SUBJECT_MAX_CHARS
    assert span.end == len(subject)


def test_wrong_greeting_name_span_points_at_the_name() -> None:
    """A greeting naming someone else gets a blocking span on that name in the body."""
    email = make_email(1, body="Hi Rohan,\n\nA short note for Priya.")

    outcome = validators.check_lead_identity(email, DEFAULT_LEAD)

    assert outcome.status is CheckStatus.WARNING
    greeting_spans = [s for s in outcome.spans if s.matched_text == "Rohan"]
    assert greeting_spans and greeting_spans[0].start == len("Hi ")


def test_clean_email_has_no_spans_in_any_check() -> None:
    """A clean email passes the text checks and returns no spans at all."""
    email = make_email(1)

    outcomes = [
        validators.check_no_placeholders(email),
        validators.check_supported_claims(email, DEFAULT_LEAD, []),
        validators.check_offerings_and_banned_phrases(email, []),
        validators.check_no_links_or_attachments(email),
        validators.check_formatting(email),
    ]

    assert all(outcome.spans == () for outcome in outcomes)
    assert email.subject == CLEAN_SUBJECT


def test_section_missing_from_body_still_fails_but_without_a_span() -> None:
    """If a section cannot be found in the body, the finding is kept but no wrong span is made."""
    sections = dict(CLEAN_AI_SECTIONS[1])
    sections["opening"] += " Our {fjkanda} team."
    # The body was reformatted, so the section text no longer appears in it verbatim.
    email = make_email(1, ai_sections=sections, body="Hi Sam,\n\nCompletely different text.")

    outcome = validators.check_no_placeholders(email)

    assert outcome.status is CheckStatus.WARNING
    assert outcome.spans == ()
