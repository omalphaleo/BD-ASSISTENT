"""Tests of the pure email rendering rules (M5-A6).

Needed because the finished email is what a prospect would receive: both bodies must be built,
the footer must appear exactly once, untrusted text must never become markup, the Unsubscribe
mailto must be correctly encoded (D-079), follow-up subjects must read "Re: ..." (decision 2) and
the Message-ID must be repeatable (decision 3). No database; data is synthetic.
"""

import html
import uuid

from app.mail.rendering import (
    MATCH_HEADER,
    build_email,
    message_id_for,
    render_html,
    render_text,
    reply_subject,
    unsubscribe_mailto,
)

MAILBOX = "rep@alphaleo.example"
FOOTER = "Alphaleo Technologies. Reply with 'unsubscribe' to opt out."
BODY = f"Hi Ada,\n\nA short opening.\n\nThanks,\nRep\n\n{FOOTER}"


def _email(**overrides: object):  # noqa: ANN202 - a RenderedEmail, kept loose for test brevity
    """A step 1 email with synthetic values; tests override single fields."""
    fields: dict[str, object] = {
        "mailbox_id": uuid.uuid4(),
        "mailbox_address": MAILBOX,
        "to_address": "ada@acme.example",
        "subject": "A subject",
        "body_text": BODY,
        "message_id": "<one@alphaleo.example>",
        "match_token": "token",
        "conversation_id": "conversation",
    }
    return build_email(**{**fields, **overrides})  # type: ignore[arg-type]


def test_both_bodies_are_built_with_the_unsubscribe_mailto() -> None:
    """HTML and plain text both exist and both carry the same Unsubscribe mailto."""
    email = _email()
    mailto = unsubscribe_mailto(MAILBOX)
    assert "<p>Hi Ada,</p>" in email.html_body
    # T-655: one link, in the footer sentence (the old test also saw the separate button).
    assert email.html_body.count("<a ") == 1
    assert "border:1px solid" not in email.html_body
    assert email.text_body.endswith(f"Unsubscribe: {mailto}")
    assert email.text_body.startswith("Hi Ada,")


def test_the_stored_footer_is_not_duplicated() -> None:
    """The footer inside the stored body appears once in each version; none is added."""
    email = _email()
    assert email.text_body.count("Reply with 'unsubscribe' to opt out.") == 1
    assert email.html_body.count("Reply with") == 1


def test_untrusted_text_never_becomes_markup() -> None:
    """Tags and ampersands in the body are escaped, so lead or AI text cannot inject HTML."""
    html = render_html("<script>alert(1)</script> & <b>bold</b>", "mailto:x@y.example")
    assert "<script" not in html
    assert "<b>" not in html
    assert "&lt;script&gt;" in html
    assert "&amp;" in html


def test_single_line_breaks_become_br_and_blank_lines_paragraphs() -> None:
    """A blank line starts a new paragraph; a single newline stays inside it as <br>."""
    html = render_html("Line one\nLine two\n\nSecond paragraph", "mailto:x@y.example")
    assert "<p>Line one<br>Line two</p>" in html
    assert "<p>Second paragraph</p>" in html


def test_mailto_opens_a_readable_message_without_the_recipient_address() -> None:
    """Subject and fixed message are encoded with %20; no "+" and no recipient address."""
    mailto = unsubscribe_mailto(MAILBOX)
    assert mailto == (
        "mailto:rep@alphaleo.example?subject=Unsubscribe&body="
        "I%20am%20not%20interested.%20Please%20unsubscribe%20me%20from%20future%20emails."
    )
    assert "+" not in mailto
    assert _email().text_body.endswith(f"Unsubscribe: {mailto}")


def test_mailto_address_cannot_break_out_of_the_url() -> None:
    """Special and non-ASCII characters of the mailbox address are encoded as UTF-8 bytes."""
    assert unsubscribe_mailto("a+b&\u00e9@x.example").startswith(
        "mailto:a%2Bb%26%C3%A9@x.example?"
    )


def test_href_attribute_is_escaped_in_html() -> None:
    """The ampersand of the mailto query is escaped inside the href attribute."""
    mailto = unsubscribe_mailto(MAILBOX)
    html = render_html("Hi", mailto)
    expected = mailto.replace("&", "&amp;")
    assert f'href="{expected}"' in html


def test_text_version_ends_with_the_unsubscribe_line() -> None:
    """The plain text keeps the body as stored and appends one Unsubscribe line."""
    assert render_text("Hi\n", "mailto:x@y.example") == "Hi\n\nUnsubscribe: mailto:x@y.example"


def test_follow_up_subject_is_re_without_stacking() -> None:
    """A follow-up reads "Re: subject"; an existing Re: (any case) is not doubled (decision 2)."""
    assert reply_subject("Hello") == "Re: Hello"
    assert reply_subject("Re: Hello") == "Re: Hello"
    assert reply_subject("RE: Hello") == "RE: Hello"


def test_follow_up_subject_cannot_carry_a_line_break() -> None:
    """Whitespace, including newlines, is collapsed so a subject cannot add a mail header."""
    assert reply_subject("Hi\nBcc: x@y.example") == "Re: Hi Bcc: x@y.example"


def test_message_id_is_repeatable_per_queue_row_and_uses_the_mailbox_domain() -> None:
    """The same row always gets the same id on the mailbox domain; another row gets another."""
    row = uuid.uuid4()
    first = message_id_for(row, MAILBOX)
    assert first == message_id_for(row, MAILBOX)
    assert first != message_id_for(uuid.uuid4(), MAILBOX)
    assert first.startswith("<") and first.endswith("@alphaleo.example>")


def test_first_email_has_no_threading_headers() -> None:
    """Step 1 starts a conversation: no In-Reply-To and no References."""
    email = _email()
    assert email.in_reply_to is None
    assert email.references == ()
    assert email.match_token == "token"
    assert MATCH_HEADER == "X-Alphaleo-Match"


def test_follow_up_replies_to_the_last_email_and_references_all() -> None:
    """In-Reply-To is the latest earlier id and References lists all of them, oldest first."""
    email = _email(
        message_id="<three@alphaleo.example>",
        earlier_message_ids=["<one@alphaleo.example>", "<two@alphaleo.example>"],
    )
    assert email.in_reply_to == "<two@alphaleo.example>"
    assert email.references == ("<one@alphaleo.example>", "<two@alphaleo.example>")


NEW_FOOTER = "Alphaleo Technologies. To opt out, click Unsubscribe."


def _link(mailto: str) -> str:
    """The opening tag of the footer link as render_html writes it (T-529)."""
    href = html.escape(mailto, quote=True)
    return f'<a href="{href}" style="color:#374151;text-decoration:underline">'


def test_the_footer_word_is_a_link_with_the_unsubscribe_mailto() -> None:
    """T-529: the new footer sentence ends in a linked Unsubscribe that opens the ready mailto."""
    email = _email(body_text=f"Hi Ada,\n\nA short opening.\n\n{NEW_FOOTER}")
    mailto = unsubscribe_mailto(MAILBOX)

    assert f"<p>Alphaleo Technologies. To opt out, click {_link(mailto)}Unsubscribe</a>.</p>" in (
        email.html_body
    )


def test_the_old_quoted_footer_still_gets_a_link() -> None:
    """Drafts written with the old footer keep working: the quoted word becomes the link."""
    email = _email()
    mailto = unsubscribe_mailto(MAILBOX)

    assert f"Reply with &#x27;{_link(mailto)}unsubscribe</a>&#x27; to opt out." in email.html_body


def test_only_the_first_occurrence_in_the_footer_is_linked() -> None:
    """A second "unsubscribe" in the footer stays plain text."""
    footer = "To unsubscribe, click here. Unsubscribe is easy."
    email = _email(body_text=f"Hi Ada,\n\nOpening.\n\n{footer}")

    footer_html = email.html_body.split("<p>To ")[1].split("</p>")[0]

    assert footer_html.count("<a ") == 1
    assert footer_html.endswith("Unsubscribe is easy.")
    assert ">unsubscribe</a>, click here." in footer_html


def test_the_footer_stays_escaped_around_the_link() -> None:
    """Markup in the footer is escaped; only the matched word becomes a link."""
    footer = "Acme <b>& Co</b>. To opt out, click Unsubscribe."
    email = _email(body_text=f"Hi Ada,\n\nOpening.\n\n{footer}")

    assert "Acme &lt;b&gt;&amp; Co&lt;/b&gt;. To opt out, click <a " in email.html_body
    assert "<b>" not in email.html_body


def test_a_last_paragraph_without_the_word_is_not_linked() -> None:
    """Without the opt-out word the paragraph is unchanged; a one-line Unsubscribe link is added."""
    email = _email(body_text="Hi Ada,\n\nA short opening.\n\nThanks, Rep")

    assert "<p>Thanks, Rep</p>" in email.html_body
    assert email.html_body.count("<a ") == 1  # the fallback link (T-655), not a button
    assert email.html_body.endswith("Unsubscribe</a></p></div>")


def test_no_button_is_added_and_the_plain_text_is_unchanged_by_the_footer_link() -> None:
    """T-655: no separate button; the plain text is the stored body plus the Unsubscribe: line."""
    email = _email(body_text=f"Hi Ada,\n\nA short opening.\n\n{NEW_FOOTER}")
    mailto = unsubscribe_mailto(MAILBOX)

    assert email.html_body.count("<a ") == 1  # the footer word only
    assert email.html_body.endswith("Unsubscribe</a>.</p></div>")
    assert "border:1px solid" not in email.html_body
    stored = f"Hi Ada,\n\nA short opening.\n\n{NEW_FOOTER}"
    assert email.text_body == f"{stored}\n\nUnsubscribe: {mailto}"
