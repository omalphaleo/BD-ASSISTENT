"""Tests of the company signature in the finished email: HTML, text and the fallback (T-523).

Needed because the signature is what a prospect sees under every email: it must show the logo as
a picture and the links as text, drop the lines whose value is empty, escape every value, keep the
HTML and plain-text versions identical in content, leave the footer and the Unsubscribe button
exactly as before, and leave any body of an unexpected shape untouched. Pure functions, no
database; all data is synthetic.
"""

import html as html_module
import uuid
from dataclasses import replace

from app.content.company_profile import DEFAULT_COMPANY_PROFILE
from app.mail.rendering import build_email, render_html, render_text, unsubscribe_mailto
from app.mail.signature import SignatureData, build_signature

MAILBOX = "rep@alphaleo.example"
RECIPIENT = "ada@acme.example"
FOOTER = "Alphaleo Technologies. Reply with 'unsubscribe' to opt out."
OLD_SIGNATURE = "Sam Rivera\nAlphaleo"
BODY = (
    "Hi Ada,\n\nA short opening.\n\nWould a 15-minute call be useful?\n\n"
    f"{OLD_SIGNATURE}\n\n{FOOTER}"
)
MAILTO = unsubscribe_mailto(MAILBOX, RECIPIENT)

FULL = SignatureData(
    rep_name="Sam Rivera",
    title_line="Business Development Manager - Alphaleo",
    website=DEFAULT_COMPANY_PROFILE.website,
    linkedin_url=DEFAULT_COMPANY_PROFILE.linkedin_url,
    location=DEFAULT_COMPANY_PROFILE.location,
    tagline="Salesforce, done right",
    logo_url=DEFAULT_COMPANY_PROFILE.logo_url,
)


def test_text_signature_has_one_item_per_line_with_full_urls_and_no_logo() -> None:
    """The plain text lists name, title, full links, location and the quoted tagline; no logo."""
    text = build_signature(FULL).text

    assert text.splitlines() == [
        "Sam Rivera",
        "Business Development Manager - Alphaleo",
        "Website: https://alphaleo.tech/",
        "LinkedIn: https://www.linkedin.com/company/alphaleo/home/",
        "Hyderabad, Telangana",
        '"Salesforce, done right"',
    ]
    assert "png" not in text


def test_html_signature_has_a_logo_cell_and_a_details_cell() -> None:
    """The HTML is a two-cell table: the logo image on the left, bold name and title, links."""
    html = build_signature(FULL).html

    assert '<table role="presentation"' in html
    assert html.count("<td ") == 2
    assert (
        '<img src="https://alphaleo.tech/wp-content/uploads/2025/11/alphaleo-logo-transparent.png"'
        in html
    )
    assert 'alt="Alphaleo"' in html and 'width="96"' in html and 'border="0"' in html
    assert 'width="110"' in html
    assert '<div style="margin:0;font-weight:bold;">Sam Rivera</div>' in html
    assert "font-weight:bold;\">Business Development Manager - Alphaleo</div>" in html
    # Links show a short domain as the visible text and the full address in the href.
    assert 'Website: <a href="https://alphaleo.tech/"' in html and ">alphaleo.tech</a>" in html
    assert 'href="https://www.linkedin.com/company/alphaleo/home/"' in html
    assert ">linkedin.com/company/alphaleo</a>" in html
    assert "Hyderabad, Telangana" in html
    assert "&quot;Salesforce, done right&quot;" in html


def test_html_signature_uses_only_inline_styles_and_one_image() -> None:
    """No classes, scripts, style blocks, extra images or icon characters: one <img> only."""
    html = build_signature(FULL).html

    assert html.count("<img ") == 1
    for forbidden in ("class=", "<script", "<style", "<link", "url(", "@import"):
        assert forbidden not in html
    assert all(ord(char) < 128 for char in html)  # no emoji or icon characters


def test_logo_is_omitted_when_unset() -> None:
    """Without a logo address there is no image and no logo cell, in HTML; text is unchanged."""
    rendered = build_signature(replace(FULL, logo_url=""))

    assert "<img" not in rendered.html
    assert rendered.html.count("<td ") == 1
    assert rendered.text == build_signature(FULL).text


def test_empty_values_drop_their_lines() -> None:
    """An empty website, LinkedIn, location or tagline leaves no label, no blank and no quotes."""
    data = SignatureData(rep_name="Sam Rivera", title_line="Alphaleo")

    rendered = build_signature(data)

    assert rendered.text == "Sam Rivera\nAlphaleo"
    assert "Website" not in rendered.html and "LinkedIn" not in rendered.html
    assert "&quot;" not in rendered.html and "<img" not in rendered.html


def test_every_value_is_html_escaped() -> None:
    """Markup and quotes in a name, title, location or tagline are escaped, never executed."""
    data = SignatureData(
        rep_name="<b>Sam</b>",
        title_line='Boss "&" Co <i>',
        location="<script>alert(1)</script>",
        tagline='say "hi" <x>',
    )

    html = build_signature(data).html

    for raw in ("<b>", "<i>", "<script", "<x>"):
        assert raw not in html
    assert "&lt;b&gt;Sam&lt;/b&gt;" in html
    assert "Boss &quot;&amp;&quot; Co &lt;i&gt;" in html
    assert "&lt;script&gt;" in html


def test_unsafe_addresses_are_left_out_even_if_they_reach_the_renderer() -> None:
    """A javascript: website, an http logo or a foreign LinkedIn host is ignored at render time."""
    data = SignatureData(
        rep_name="Sam Rivera",
        title_line="Alphaleo",
        website="javascript:alert(1)",
        linkedin_url="https://evil.example/company/x",
        logo_url="http://alphaleo.tech/logo.png",
    )

    rendered = build_signature(data)

    assert "javascript" not in rendered.html and "javascript" not in rendered.text
    assert "evil.example" not in rendered.html and "evil.example" not in rendered.text
    assert "<img" not in rendered.html


def test_a_quote_in_an_address_cannot_leave_the_attribute() -> None:
    """An address holding a quote is refused, so it cannot add an attribute such as onerror."""
    data = SignatureData(
        rep_name="Sam Rivera",
        title_line="Alphaleo",
        logo_url='https://alphaleo.tech/x.png" onerror="alert(1)',
    )

    assert "onerror" not in build_signature(data).html


def test_html_loads_nothing_from_a_third_party_host() -> None:
    """The only absolute addresses are the configured website, LinkedIn page and logo."""
    html = build_signature(FULL).html

    hosts = {part.split("/")[0] for part in html.split("https://")[1:]}
    hosts = {host.split('"')[0] for host in hosts}
    assert hosts == {"alphaleo.tech", "www.linkedin.com"}


def test_body_with_signature_and_footer_gets_the_new_signature_in_html_and_text() -> None:
    """The old signature paragraph is replaced; greeting, text, footer and button stay."""
    html = render_html(BODY, MAILTO, FULL)
    text = render_text(BODY, MAILTO, FULL)

    assert "<p>Hi Ada,</p>" in html and "<p>Would a 15-minute call be useful?</p>" in html
    assert "<table" in html and "<p>Sam Rivera<br>Alphaleo</p>" not in html
    # T-529: the footer's "unsubscribe" is now a link to the same mailto (the text is unchanged).
    href = html_module.escape(MAILTO, quote=True)
    link = f'<a href="{href}" style="color:#374151;text-decoration:underline">unsubscribe</a>'
    assert f"<p>Alphaleo Technologies. Reply with &#x27;{link}&#x27; to opt out.</p>" in html
    assert html.endswith(">Unsubscribe</a></p></div>")
    assert html.index("<table") < html.index("Reply with")
    assert text.startswith("Hi Ada,\n\nA short opening.\n\nWould a 15-minute call be useful?\n\n")
    assert build_signature(FULL).text in text
    assert text.endswith(f"{FOOTER}\n\nUnsubscribe: {MAILTO}")
    assert "Sam Rivera\nAlphaleo\n" not in text


def test_footer_appears_once_and_the_unsubscribe_button_is_intact() -> None:
    """After the swap the footer is still printed once and the mailto button is unchanged."""
    html = render_html(BODY, MAILTO, FULL)

    assert html.count("Reply with") == 1
    assert render_text(BODY, MAILTO, FULL).count("Reply with") == 1
    assert (
        'href="mailto:rep@alphaleo.example?subject=Unsubscribe&amp;body=ada%40acme.example"' in html
    )


def test_html_and_text_signatures_carry_the_same_lines() -> None:
    """Both versions come from one function: the visible text of the HTML matches the text."""
    rendered = build_signature(FULL)

    for line in ("Sam Rivera", "Business Development Manager - Alphaleo", "Hyderabad, Telangana"):
        assert line in rendered.text and line in rendered.html
    assert "Website: " in rendered.text and "Website: " in rendered.html
    assert "LinkedIn: " in rendered.text and "LinkedIn: " in rendered.html


def test_body_without_the_expected_shape_is_rendered_as_stored() -> None:
    """No footer last, or no signature paragraph naming the rep: output equals the old output."""
    shapes = [
        f"Hi Ada,\n\nSomething else\n\n{FOOTER}",  # the paragraph before is not a signature
        "Hi Ada,\n\nOnly text, no footer at all",
        f"{FOOTER}\n\nSam Rivera\nAlphaleo",  # footer is not last
        FOOTER,  # a single paragraph
    ]
    for body in shapes:
        assert render_html(body, MAILTO, FULL) == render_html(body, MAILTO)
        assert render_text(body, MAILTO, FULL) == render_text(body, MAILTO)
        assert "<table" not in render_html(body, MAILTO, FULL)


def test_no_signature_data_keeps_the_old_rendering() -> None:
    """Without signature data (None) the body is rendered exactly as before this feature."""
    assert "<table" not in render_html(BODY, MAILTO, None)
    assert render_text(BODY, MAILTO, None) == f"{BODY}\n\nUnsubscribe: {MAILTO}"


def test_build_email_passes_the_signature_to_both_bodies() -> None:
    """build_email swaps the signature in the HTML and in the plain text of one RenderedEmail."""
    email = build_email(
        mailbox_id=uuid.uuid4(),
        mailbox_address=MAILBOX,
        to_address=RECIPIENT,
        subject="A subject",
        body_text=BODY,
        message_id="<one@alphaleo.example>",
        match_token="token",
        conversation_id="conversation",
        signature=FULL,
    )

    assert "<table" in email.html_body and "alphaleo-logo-transparent.png" in email.html_body
    assert "Website: https://alphaleo.tech/" in email.text_body
    assert "alphaleo-logo-transparent.png" not in email.text_body


def test_default_company_location_is_hyderabad_telangana() -> None:
    """The seeded default location, used until an admin saves, is "Hyderabad, Telangana"."""
    assert DEFAULT_COMPANY_PROFILE.location == "Hyderabad, Telangana"
