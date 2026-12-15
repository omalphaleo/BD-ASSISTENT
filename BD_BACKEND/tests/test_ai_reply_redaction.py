"""Tests for prepare_reply_text: quotes and signatures out, contact details masked, length capped.

Needed because reply text leaves the app for the AI, so no email address, phone number or
LinkedIn URL may travel (ai-adapter rule) and quoted history must not mislead the classifier
(M6-A4 decisions 1 and 7). Pure functions, no database, synthetic text only.
"""

from app.ai.payloads import contains_contact_details
from app.ai.reply_redaction import MAX_REPLY_CHARS, prepare_reply_text


def test_quoted_history_after_on_wrote_is_removed() -> None:
    """A reply above an 'On ... wrote:' block keeps only the new text."""
    quote = "On Mon, 3 Dec 2026, Sam <sam@example.com> wrote:\n> Hello there"
    text = f"Sure, send me details.\n\n{quote}"
    assert prepare_reply_text(text) == "Sure, send me details."


def test_wrapped_on_wrote_line_is_removed() -> None:
    """An 'On ... wrote:' header wrapped onto two lines is still recognised."""
    quote = "On Mon, 3 Dec 2026 at 10:00, Sam Example\n<x@example.com> wrote:\n> Hi"
    text = f"Not now, thanks.\n\n{quote}"
    assert prepare_reply_text(text) == "Not now, thanks."


def test_outlook_header_block_and_original_message_are_removed() -> None:
    """Outlook-style From/Sent headers and an Original Message rule start the cut."""
    outlook = "Please remove me.\n\nFrom: Sam\nSent: Monday\nTo: Jo\nSubject: Hi"
    original = "Interested.\n-----Original Message-----\nHello"
    assert prepare_reply_text(outlook) == "Please remove me."
    assert prepare_reply_text(original) == "Interested."


def test_signature_delimiter_and_mobile_footer_are_removed() -> None:
    """Text after '-- ' or 'Sent from my ...' is a signature and is dropped."""
    assert prepare_reply_text("Sounds good.\n-- \nJo Example\nCEO") == "Sounds good."
    assert prepare_reply_text("Sounds good.\nSent from my iPhone") == "Sounds good."


def test_quoted_lines_are_dropped_but_inline_answers_stay() -> None:
    """Lines starting with '>' go; an answer written between quoted lines is kept."""
    text = "> Can we talk Tuesday?\nYes, Tuesday works.\n> And bring the deck?\nYes."
    assert prepare_reply_text(text) == "Yes, Tuesday works.\nYes."


def test_email_phone_and_linkedin_are_masked() -> None:
    """Contact details in the new text are replaced by a marker, so none reach the AI."""
    text = "Call me on +91 98765 43210 or mail jo@example.com, https://www.linkedin.com/in/jo"
    result = prepare_reply_text(text)
    assert not contains_contact_details(result)
    assert result.count("[removed]") == 3


def test_all_quote_reply_falls_back_to_masked_full_text() -> None:
    """When stripping leaves nothing, the whole text is used, still masked."""
    text = "On Mon, Sam wrote:\nmail me at jo@example.com"
    result = prepare_reply_text(text)
    assert "mail me at" in result
    assert not contains_contact_details(result)


def test_blank_text_gives_empty_string() -> None:
    """A blank reply prepares to an empty string, never an error."""
    assert prepare_reply_text("  \n ") == ""


def test_long_reply_is_cut_after_redaction() -> None:
    """A reply over the cap is shortened to exactly MAX_REPLY_CHARS characters."""
    assert len(prepare_reply_text("word " * 2000)) == MAX_REPLY_CHARS
