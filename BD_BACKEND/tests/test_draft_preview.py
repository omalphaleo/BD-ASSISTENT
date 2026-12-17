"""Tests of GET /sequences/{id}/emails/{step}/preview, the email as the recipient sees it (T-527).

Needed because the review page's "Preview as recipient" must show exactly what sending will
produce, to the right people only, and must never change anything: no thread, outbox row, audit
event, draft, sequence or status. Real PostgreSQL through the real app; the sending comparison
uses the real prepare_email; users, drafts and company details are synthetic.
"""

import uuid
from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import make_reviewable_sequence
from factories.core import make_user
from factories.mail import make_planned_messages
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.campaigns.drafting import rep_display_name
from app.campaigns.models import EmailDraft, EmailSequence
from app.config import get_settings
from app.content.company_profile import DEFAULT_COMPANY_PROFILE, update_company_profile
from app.content.models import EmailStructureStep
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.mail.models import MailThread, OutboxMessage
from app.mail.senders import prepare_email
from app.mail.threads import record_message_id
from app.main import app as real_app

FOOTER = "Alphaleo Technologies. Reply with 'unsubscribe' to opt out."


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User | None) -> TestClient:
    """A client signed in as the user through a real session cookie (or anonymous)."""
    client = CsrfTestClient(app)
    if user is not None:
        token, _ = services.create_session(session, user)
        client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _url(sequence: EmailSequence, step: int = 1) -> str:
    """The preview route of one email of a sequence."""
    return f"/sequences/{sequence.id}/emails/{step}/preview"


def _sign_drafts(db: Session, sequence: EmailSequence, owner: User) -> None:
    """Give the sequence's three drafts a body ending "signature, footer" and a first subject.

    The signature paragraph starts with the owner's display name, as the composer writes it, so
    the renderer recognises it. Saved with a flush only: the preview reads the saved draft.
    """
    drafts = db.scalars(select(EmailDraft).where(EmailDraft.sequence_id == sequence.id)).all()
    for draft in drafts:
        name = rep_display_name(owner)
        draft.body = f"Hi Ada,\n\nA short opening.\n\n{name}\nAlphaleo\n\n{FOOTER}"
        if draft.step == EmailStructureStep.FIRST_EMAIL:
            draft.subject = "A subject"
    db.flush()


def _counts(db: Session) -> dict[str, int]:
    """Row counts of every table the preview must leave alone."""
    models = {
        "threads": MailThread,
        "outbox": OutboxMessage,
        "audit": AuditLog,
        "drafts": EmailDraft,
        "sequences": EmailSequence,
    }
    return {
        name: db.scalar(select(func.count()).select_from(model)) or 0
        for name, model in models.items()
    }


def test_the_owner_gets_the_subject_and_both_bodies(db_session: Session, app: FastAPI) -> None:
    """The owning rep gets 200 with the subject, the styled HTML (logo, table) and the text."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)
    _sign_drafts(db_session, sequence, rep)

    response = _client(db_session, app, rep).get(_url(sequence))

    assert response.status_code == 200
    body = response.json()
    assert body["subject"] == "A subject"
    assert "<table" in body["html_body"]
    assert DEFAULT_COMPANY_PROFILE.logo_url in body["html_body"]
    assert "Website: https://alphaleo.tech/" in body["text_body"]


def test_another_rep_gets_404_and_anonymous_is_refused(db_session: Session, app: FastAPI) -> None:
    """Another rep's sequence looks missing (404, no leak); without a session the route says 401."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)
    _sign_drafts(db_session, sequence, rep)

    assert _client(db_session, app, make_user(db_session)).get(_url(sequence)).status_code == 404
    assert _client(db_session, app, None).get(_url(sequence)).status_code == 401


@pytest.mark.parametrize("role", [UserRole.MANAGER, UserRole.ADMIN])
def test_a_manager_and_an_admin_may_preview_any_sequence(
    db_session: Session, app: FastAPI, role: UserRole
) -> None:
    """Managers and admins read any rep's sequence, so the preview answers 200 for them too."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)
    _sign_drafts(db_session, sequence, rep)

    response = _client(db_session, app, make_user(db_session, role=role)).get(_url(sequence))

    assert response.status_code == 200


def test_the_preview_changes_nothing(db_session: Session, app: FastAPI) -> None:
    """Row counts of threads, outbox, audit, drafts and sequences are the same after the call."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)
    _sign_drafts(db_session, sequence, rep)
    before = _counts(db_session)
    drafts_before = {
        d.id: (d.body, d.subject, d.validation_status)
        for d in db_session.scalars(select(EmailDraft).where(EmailDraft.sequence_id == sequence.id))
    }
    status_before = sequence.status
    client = _client(db_session, app, rep)

    for step in (1, 2, 3):
        assert client.get(_url(sequence, step)).status_code == 200

    assert _counts(db_session) == before
    db_session.expire_all()
    for draft in db_session.scalars(
        select(EmailDraft).where(EmailDraft.sequence_id == sequence.id)
    ):
        assert (draft.body, draft.subject, draft.validation_status) == drafts_before[draft.id]
    assert db_session.get(EmailSequence, sequence.id).status == status_before


def test_the_preview_html_equals_the_html_prepared_for_sending(
    db_session: Session, app: FastAPI
) -> None:
    """For the same saved draft and mailbox, preview and send build the same HTML, text, subject."""
    campaign, mailbox, messages = make_planned_messages(db_session)
    campaign.mailbox_id = mailbox.id  # the preview's unsubscribe link uses the campaign's mailbox
    owner = db_session.get(User, campaign.owner_id)
    assert owner is not None
    sequence_ids = {
        db_session.get(EmailDraft, message.draft_id).sequence_id for message in messages
    }
    assert len(sequence_ids) == 1
    sequence = db_session.get(EmailSequence, sequence_ids.pop())
    assert sequence is not None
    _sign_drafts(db_session, sequence, owner)
    client = _client(db_session, app, owner)

    for step, message in enumerate(messages, start=1):
        preview = client.get(_url(sequence, step)).json()
        # prepare_email is the send pipeline's builder; it may create the thread, so it runs after.
        email = prepare_email(db_session, message)
        assert preview["html_body"] == email.html_body
        assert preview["text_body"] == email.text_body
        assert preview["subject"] == email.subject
        # As the send pipeline does after step k went out: record its Message-ID in the thread, so
        # the next follow-up has an earlier email to reply to (otherwise EmailNotReadyError).
        thread = db_session.get(MailThread, message.thread_id)
        assert thread is not None
        record_message_id(db_session, thread, email.message_id)


def test_a_follow_up_subject_is_the_first_subject_with_re(
    db_session: Session, app: FastAPI
) -> None:
    """Step 2 and 3 show "Re: " plus the first email's subject, as sending builds it."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)
    _sign_drafts(db_session, sequence, rep)
    client = _client(db_session, app, rep)

    assert client.get(_url(sequence, 2)).json()["subject"] == "Re: A subject"
    assert client.get(_url(sequence, 3)).json()["subject"] == "Re: A subject"


@pytest.mark.parametrize("step", [0, 4, -1])
def test_a_step_outside_one_to_three_is_refused(
    db_session: Session, app: FastAPI, step: int
) -> None:
    """Steps other than 1, 2 and 3 answer 422, like the neighbouring email routes."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)

    assert _client(db_session, app, rep).get(_url(sequence, step)).status_code == 422


def test_an_unknown_sequence_is_404_and_a_draft_without_text_is_409(
    db_session: Session, app: FastAPI
) -> None:
    """No such sequence is 404; a saved draft with no text answers 409 with a fixed message."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)
    _sign_drafts(db_session, sequence, rep)
    client = _client(db_session, app, rep)
    assert client.get(f"/sequences/{uuid.uuid4()}/emails/1/preview").status_code == 404

    first = db_session.scalars(
        select(EmailDraft).where(
            EmailDraft.sequence_id == sequence.id, EmailDraft.step == EmailStructureStep.FIRST_EMAIL
        )
    ).one()
    first.body = "  "
    db_session.flush()
    step = 1

    response = client.get(_url(sequence, step))

    assert response.status_code == 409
    assert response.json()["detail"] == "This email has no text yet"


def test_missing_company_details_leave_their_lines_out(db_session: Session, app: FastAPI) -> None:
    """An admin who cleared the tagline, location and logo: those lines and the image vanish."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)
    _sign_drafts(db_session, sequence, rep)
    admin = make_user(db_session, role=UserRole.ADMIN)
    values = {
        "website": DEFAULT_COMPANY_PROFILE.website,
        "linkedin_url": DEFAULT_COMPANY_PROFILE.linkedin_url,
        "location": "",
        "tagline": "",
        "logo_url": "",
        "default_title": "",
    }
    update_company_profile(db_session, admin, values, expected_version=0)

    body = _client(db_session, app, rep).get(_url(sequence)).json()

    assert "<img" not in body["html_body"]
    assert "Hyderabad" not in body["html_body"]
    assert "Hyderabad" not in body["text_body"]
    assert "&quot;" not in body["html_body"]
    assert "Website: https://alphaleo.tech/" in body["text_body"]
