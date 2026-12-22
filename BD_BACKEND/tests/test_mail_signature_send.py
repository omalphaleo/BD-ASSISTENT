"""Tests that the company signature reaches the stored Outbox copy of a sent email (T-523).

Needed because the signature is built at send time from the admin-edited company details, not
stored in the draft: an already approved draft must go out with the new signature, a later admin
change must reach the next email, the stored draft text must stay as it was, and a draft without a
signature section must be sent as before. Real PostgreSQL and the MockSender; synthetic data.
"""

import html
import re

from factories.core import make_user
from factories.mail import make_planned_messages
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.campaigns.drafting import rep_display_name
from app.campaigns.models import Campaign, EmailDraft
from app.content.company_profile import DEFAULT_COMPANY_PROFILE, update_company_profile
from app.core.models import User, UserRole
from app.mail.models import OutboxMessage
from app.mail.rendering import unsubscribe_mailto
from app.mail.senders import deliver_message
from app.outreach.models import Mailbox, OutreachMessage

FOOTER = "Alphaleo Technologies. Reply with 'unsubscribe' to opt out."
# Every mailto link of an email body as (href, link text); the signature's web links are not mailto.
MAILTO_LINK = re.compile(r'<a href="(mailto:[^"]*)"[^>]*>([^<]*)</a>')


def _sign_first_draft(db: Session, message: OutreachMessage) -> str:
    """Give the message's draft a body that ends "signature, footer" and return that body.

    The signature paragraph starts with the campaign owner's display name, as the composer
    writes it, so the renderer recognises it.
    """
    draft = db.get(EmailDraft, message.draft_id)
    assert draft is not None
    campaign = db.get(Campaign, message.campaign_id)
    assert campaign is not None
    owner = db.get(User, campaign.owner_id)
    assert owner is not None
    draft.body = f"Hi Ada,\n\nA short opening.\n\n{rep_display_name(owner)}\nAlphaleo\n\n{FOOTER}"
    db.flush()
    return draft.body


def _copy(db: Session) -> OutboxMessage:
    """The one Outbox copy written by the test."""
    return db.scalars(select(OutboxMessage)).one()


def test_sent_copy_holds_the_new_signature_with_the_seeded_defaults(db_session: Session) -> None:
    """With nothing saved, the copy shows the default logo, links and "Hyderabad, Telangana"."""
    _, _, messages = make_planned_messages(db_session)
    _sign_first_draft(db_session, messages[0])
    mailbox = db_session.get(Mailbox, messages[0].mailbox_id)
    assert mailbox is not None

    deliver_message(db_session, messages[0])

    copy = _copy(db_session)
    assert "<table" in copy.body_html
    assert DEFAULT_COMPANY_PROFILE.logo_url in copy.body_html
    assert "Hyderabad, Telangana" in copy.body_html
    assert "Website: https://alphaleo.tech/" in copy.body_text
    assert "LinkedIn: https://www.linkedin.com/company/alphaleo/home/" in copy.body_text
    assert "Hyderabad, Telangana" in copy.body_text
    assert DEFAULT_COMPANY_PROFILE.logo_url not in copy.body_text
    # The footer is there once, and its opt-out word is the only unsubscribe link (T-655).
    assert copy.body_text.count("Reply with") == 1
    href = html.escape(unsubscribe_mailto(mailbox.address))
    assert MAILTO_LINK.findall(copy.body_html) == [(href, "unsubscribe")]


def test_the_stored_draft_text_is_not_changed_by_sending(db_session: Session) -> None:
    """The signature is added at render time: the draft body keeps its original text."""
    _, _, messages = make_planned_messages(db_session)
    original = _sign_first_draft(db_session, messages[0])

    deliver_message(db_session, messages[0])

    draft = db_session.get(EmailDraft, messages[0].draft_id)
    assert draft is not None and draft.body == original


def test_an_admin_change_reaches_the_next_email(db_session: Session) -> None:
    """A tagline and default title saved by an admin appear in the next email's copy."""
    _, _, messages = make_planned_messages(db_session)
    _sign_first_draft(db_session, messages[0])
    admin = make_user(db_session, role=UserRole.ADMIN)
    values = {
        "website": DEFAULT_COMPANY_PROFILE.website,
        "linkedin_url": DEFAULT_COMPANY_PROFILE.linkedin_url,
        "location": DEFAULT_COMPANY_PROFILE.location,
        "tagline": "Salesforce, done right",
        "logo_url": "",
        "default_title": "Business Development Manager",
    }
    update_company_profile(db_session, admin, values, expected_version=0)

    deliver_message(db_session, messages[0])

    copy = _copy(db_session)
    assert "Business Development Manager - Alphaleo" in copy.body_text
    assert '"Salesforce, done right"' in copy.body_text
    assert "&quot;Salesforce, done right&quot;" in copy.body_html
    assert "<img" not in copy.body_html  # the admin cleared the logo


def test_a_draft_without_a_signature_section_is_sent_as_before(db_session: Session) -> None:
    """A body that does not end "signature, footer" gets no table and keeps its old rendering."""
    _, _, messages = make_planned_messages(db_session)
    draft = db_session.get(EmailDraft, messages[0].draft_id)
    assert draft is not None
    draft.body = f"Hi Ada,\n\nJust a short note.\n\n{FOOTER}"
    db_session.flush()

    deliver_message(db_session, messages[0])

    copy = _copy(db_session)
    assert "<table" not in copy.body_html and "<img" not in copy.body_html
    assert "Website:" not in copy.body_text
    assert copy.body_text.startswith("Hi Ada,\n\nJust a short note.\n\n")
