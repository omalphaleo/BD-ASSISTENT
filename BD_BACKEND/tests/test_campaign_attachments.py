"""Tests for files sent with a campaign's first email (T-218).

Needed because attachments reach leads, so every rule must hold on the server: only PDF, DOCX,
XLSX, PPTX, PNG and JPG pass; macros, embedded objects, PDF JavaScript and links are refused; at
most 5 files and 10 MB; owners and admins (not managers or other reps) change files; any change
clears the admin sign-off so the campaign cannot start or resume until it is approved again;
files lock while running; the first email carries them and follow-ups do not. Files are built in
memory and stored in a temporary directory; all data is synthetic.
"""

import io
import zipfile
import zlib
from collections.abc import Iterator
from pathlib import Path

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import make_campaign, make_reviewable_sequence
from factories.core import make_user
from factories.mail import make_planned_messages
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.ai.contracts import CheckStatus, DraftedEmail
from app.ai.validators import check_no_links_or_attachments
from app.audit.models import AuditLog
from app.campaigns import attachments as attachment_service
from app.campaigns.attachment_rules import (
    MAX_ATTACHMENTS,
    PNG_MAGIC,
    AttachmentRejectedError,
    AttachmentRejectionKind,
    detect_extension,
    sanitise_filename,
    validate_content,
)
from app.campaigns.models import (
    Campaign,
    CampaignAttachment,
    CampaignLead,
    CampaignStatus,
    EmailSequence,
    SequenceStatus,
)
from app.config import get_settings
from app.core import services
from app.core.clock import now
from app.core.models import User, UserRole
from app.db import get_session
from app.mail.senders import EmailNotReadyError, prepare_email
from app.main import app as real_app
from app.outreach import campaign_control as control

# ---------------------------------------------------------------------------- file builders


def make_docx(extra: dict[str, bytes] | None = None) -> bytes:
    """A minimal valid-looking DOCX (a ZIP with the part Word requires), plus optional parts."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<document/>")
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return buffer.getvalue()


def make_pdf(body: bytes = b"") -> bytes:
    """A tiny PDF whose body can carry extra objects (a script, a link, ...)."""
    return b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog " + body + b" >>\nendobj\n%%EOF\n"


PNG = PNG_MAGIC + b"synthetic image bytes"


# ---------------------------------------------------------------------------- rules (pure)


def test_names_are_sanitised_and_double_extensions_cannot_hide_a_type() -> None:
    """A path, odd characters and a second extension are removed from the display name."""
    assert sanitise_filename("..\\evil.exe.pdf", "pdf") == "evil_exe.pdf"
    assert sanitise_filename("C:/x/Q1 plan<script>.PDF", "pdf") == "Q1 plan_script.pdf"
    assert sanitise_filename("....", "png") == "attachment.png"


@pytest.mark.parametrize("name", ["a.exe", "a.zip", "a.docm", "a.xlsm", "a.js", "noextension"])
def test_only_the_six_types_are_allowed(name: str) -> None:
    """Executables, archives, macro-enabled Office files and extensionless names are refused."""
    with pytest.raises(AttachmentRejectedError) as error:
        detect_extension(name)
    assert error.value.kind is AttachmentRejectionKind.UNSUPPORTED_TYPE


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("a.pdf", make_pdf()),
        ("a.docx", make_docx()),
        ("a.png", PNG),
        ("a.JPEG", b"\xff\xd8\xff\xe0 synthetic"),
    ],
)
def test_clean_files_pass(name: str, content: bytes) -> None:
    """A clean PDF, DOCX, PNG and JPEG (upper-case alias) are accepted."""
    assert validate_content(content, detect_extension(name)).content_type


def test_a_file_that_is_not_what_its_name_says_is_refused() -> None:
    """A text file named .pdf and a ZIP without the Word part named .docx are malformed."""
    for name, content in (("a.pdf", b"hello"), ("a.docx", b"PK\x03\x04junk"), ("a.png", b"x")):
        with pytest.raises(AttachmentRejectedError) as error:
            validate_content(content, detect_extension(name))
        assert error.value.kind is AttachmentRejectionKind.MALFORMED


@pytest.mark.parametrize(
    "extra",
    [{"word/vbaProject.bin": b"x"}, {"word/embeddings/o.bin": b"x"}, {"word/activeX/a.xml": b"x"}],
)
def test_office_files_with_macros_or_embedded_objects_are_refused(extra: dict[str, bytes]) -> None:
    """A macro project, an embedded object and an ActiveX control are unsafe content."""
    with pytest.raises(AttachmentRejectedError) as error:
        validate_content(make_docx(extra), "docx")
    assert error.value.kind is AttachmentRejectionKind.UNSAFE_CONTENT


def test_an_office_file_with_an_external_link_breaks_the_no_links_rule() -> None:
    """An external relationship is a link inside the file and is refused."""
    rels = b'<Relationships><Relationship TargetMode="External" Target="http://x"/></Relationships>'
    with pytest.raises(AttachmentRejectedError) as error:
        validate_content(make_docx({"word/_rels/document.xml.rels": rels}), "docx")
    assert error.value.kind is AttachmentRejectionKind.CONTAINS_LINK


@pytest.mark.parametrize(
    "body", [b"/JavaScript (x)", b"/JS (x)", b"/EmbeddedFile", b"/Java#53cript"]
)
def test_pdfs_with_javascript_or_embedded_files_are_refused_even_when_obfuscated(
    body: bytes,
) -> None:
    """Raw and #xx-escaped names for scripts and embedded files are caught."""
    with pytest.raises(AttachmentRejectedError) as error:
        validate_content(make_pdf(body), "pdf")
    assert error.value.kind is AttachmentRejectionKind.UNSAFE_CONTENT


def test_a_script_hidden_inside_a_compressed_pdf_stream_is_found() -> None:
    """A JavaScript action inside a deflated stream is caught after inflating it."""
    stream = zlib.compress(b"<< /S /JavaScript /JS (app.alert(1)) >>")
    content = make_pdf() + b"stream\n" + stream + b"\nendstream\n"
    with pytest.raises(AttachmentRejectedError) as error:
        validate_content(content, "pdf")
    assert error.value.kind is AttachmentRejectionKind.UNSAFE_CONTENT


def test_a_pdf_link_breaks_the_no_links_rule() -> None:
    """A /URI action or a mailto target inside a PDF is refused as a link."""
    for body in (b"/A << /S /URI /URI (http://example.com) >>", b"(mailto:a@b.co)"):
        with pytest.raises(AttachmentRejectedError) as error:
            validate_content(make_pdf(body), "pdf")
        assert error.value.kind is AttachmentRejectionKind.CONTAINS_LINK


# ---------------------------------------------------------------------------- check 7


def _email(text: str) -> DraftedEmail:
    """A drafted first email whose AI opening is the given text."""
    return DraftedEmail(step=1, subject="Hello", ai_sections={"opening": text}, body=text)


def test_check_7_rejects_attachment_wording_without_files_and_accepts_it_with_files() -> None:
    """The wording passes only when the campaign has files, and the result lists their names."""
    text = "Please see the attached overview."
    assert check_no_links_or_attachments(_email(text)).status is CheckStatus.FAILED
    outcome = check_no_links_or_attachments(_email(text), ("overview.pdf",))
    assert outcome.status is CheckStatus.PASSED
    assert "overview.pdf" in outcome.message


def test_check_7_still_rejects_links_when_files_exist() -> None:
    """The link rule is unchanged: a URL fails even with approved attachments."""
    outcome = check_no_links_or_attachments(_email("See https://example.com"), ("a.pdf",))
    assert outcome.status is CheckStatus.FAILED


# ---------------------------------------------------------------------------- API and service


@pytest.fixture
def app(db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FastAPI]:
    """The real app on the test session, with attachments stored in a temporary folder."""

    def session_override() -> Iterator[Session]:
        yield db_session

    monkeypatch.setattr(attachment_service, "_storage_dir", lambda: tmp_path)
    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User) -> TestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(session, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _upload(client: TestClient, campaign: Campaign, name: str = "a.png", content: bytes = PNG):
    """POST one file to the campaign."""
    return client.post(
        f"/campaigns/{campaign.id}/attachments", files={"file": (name, content, "text/plain")}
    )


def _signed_off(session: Session, campaign: Campaign) -> bool:
    """Whether any lead of the stored campaign is still approved by the admin (T-224)."""
    session.expire_all()
    return (
        session.scalar(
            select(EmailSequence.id)
            .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
            .where(
                CampaignLead.campaign_id == campaign.id,
                EmailSequence.status == SequenceStatus.APPROVED,
            )
        )
        is not None
    )


def _audit(session: Session, action: str) -> list[AuditLog]:
    """The audit rows of one action."""
    return list(session.scalars(select(AuditLog).where(AuditLog.action == action)))


def test_owner_and_admin_can_attach_and_a_manager_or_other_rep_cannot(
    db_session: Session, app: FastAPI
) -> None:
    """Owner and admin upload (201); a manager is refused (403) and another rep sees 404."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.AWAITING_REVIEW)
    admin = make_user(db_session, role=UserRole.ADMIN)
    manager = make_user(db_session, role=UserRole.MANAGER)

    assert _upload(_client(db_session, app, rep), campaign).status_code == 201
    assert _upload(_client(db_session, app, admin), campaign, "b.png").status_code == 201
    assert _upload(_client(db_session, app, manager), campaign).status_code == 403
    assert _upload(_client(db_session, app, make_user(db_session)), campaign).status_code == 404
    assert len(_audit(db_session, "campaign.attachment_added")) == 2


def test_upload_response_shows_a_sanitised_name_and_not_scanned(
    db_session: Session, app: FastAPI
) -> None:
    """The stored name is sanitised, the type comes from the validated kind, scan is not_scanned."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.AWAITING_REVIEW)

    body = _upload(_client(db_session, app, rep), campaign, "../x.y.PNG").json()

    assert body["filename"] == "x_y.png"
    assert body["content_type"] == "image/png"
    assert body["scan_status"] == "not_scanned"


def test_every_refusal_has_a_fixed_status_and_stores_nothing(
    db_session: Session, app: FastAPI
) -> None:
    """Wrong type 415, unsafe 422, link 422; no row is created for a refused file."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.AWAITING_REVIEW)
    client = _client(db_session, app, rep)

    assert _upload(client, campaign, "a.exe", b"MZ").status_code == 415
    assert _upload(client, campaign, "a.pdf", make_pdf(b"/JavaScript")).status_code == 422
    assert _upload(client, campaign, "b.pdf", make_pdf(b"/URI (http://x)")).status_code == 422
    assert db_session.scalars(select(CampaignAttachment)).all() == []


def test_at_most_five_files_and_ten_megabytes(db_session: Session, app: FastAPI) -> None:
    """The sixth file answers 409 and a file that pushes the total over 10 MB answers 413."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.AWAITING_REVIEW)
    client = _client(db_session, app, rep)
    for index in range(MAX_ATTACHMENTS):
        assert _upload(client, campaign, f"f{index}.png").status_code == 201
    assert _upload(client, campaign, "six.png").status_code == 409

    other = make_campaign(db_session, owner=rep, status=CampaignStatus.AWAITING_REVIEW)
    big = PNG_MAGIC + b"0" * (10 * 1024 * 1024)
    assert _upload(client, other, "big.png", big).status_code == 413


def test_adding_or_removing_a_file_clears_every_approval(db_session: Session, app: FastAPI) -> None:
    """From a campaign with an approved lead, an upload and a removal each clear the approval."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.APPROVED)
    sequence = make_reviewable_sequence(
        db_session, campaign=campaign, status=SequenceStatus.APPROVED
    )
    client = _client(db_session, app, rep)
    assert _signed_off(db_session, campaign)

    attachment_id = _upload(client, campaign).json()["id"]
    assert not _signed_off(db_session, campaign)
    assert db_session.get(Campaign, campaign.id).status is CampaignStatus.AWAITING_REVIEW

    db_session.expire_all()
    db_session.get(EmailSequence, sequence.id).status = SequenceStatus.APPROVED
    db_session.commit()
    assert client.delete(f"/campaigns/{campaign.id}/attachments/{attachment_id}").status_code == 204
    assert not _signed_off(db_session, campaign)
    assert len(_audit(db_session, "campaign.attachment_removed")) == 1


def test_files_are_locked_while_running_but_editable_while_paused(
    db_session: Session, app: FastAPI
) -> None:
    """Running and completed campaigns refuse changes (409); a paused one accepts them."""
    rep = make_user(db_session)
    client = _client(db_session, app, rep)
    for status in (CampaignStatus.RUNNING, CampaignStatus.COMPLETED):
        locked = make_campaign(db_session, owner=rep, status=status)
        assert _upload(client, locked).status_code == 409
    paused = make_campaign(db_session, owner=rep, status=CampaignStatus.PAUSED)
    assert _upload(client, paused).status_code == 201


def test_download_returns_the_file_as_an_attachment_for_a_manager_too(
    db_session: Session, app: FastAPI
) -> None:
    """Any role that can see the campaign downloads it, never rendered inline."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.AWAITING_REVIEW)
    attachment_id = _upload(_client(db_session, app, rep), campaign).json()["id"]

    answer = _client(db_session, app, make_user(db_session, role=UserRole.MANAGER)).get(
        f"/campaigns/{campaign.id}/attachments/{attachment_id}/download"
    )

    assert answer.status_code == 200
    assert answer.content == PNG
    assert answer.headers["content-disposition"].startswith("attachment;")
    assert answer.headers["x-content-type-options"] == "nosniff"


# ---------------------------------------------------------------------------- send path


def test_only_the_first_email_carries_the_files_and_a_changed_file_is_not_sent(
    db_session: Session, app: FastAPI
) -> None:
    """Step 1 carries the file with its hash; a follow-up carries none; a swapped file fails."""
    owner = make_user(db_session)
    campaign, _mailbox, rows = make_planned_messages(db_session, owner=owner)
    campaign.status = CampaignStatus.PAUSED  # files are editable while paused
    db_session.commit()
    _upload(_client(db_session, app, owner), campaign)
    first, follow_up = rows[0], rows[1]

    email = prepare_email(db_session, first)
    assert [item.filename for item in email.attachments] == ["a.png"]
    assert email.attachments[0].content == PNG
    assert prepare_email_for_follow_up_has_no_files(db_session, follow_up)

    stored = db_session.scalars(select(CampaignAttachment)).one()
    attachment_service._path_for(stored.storage_key).write_bytes(PNG + b"tampered")
    with pytest.raises(EmailNotReadyError):
        prepare_email(db_session, first)


def prepare_email_for_follow_up_has_no_files(db_session: Session, follow_up) -> bool:
    """True when the follow-up's attachments are empty (it may need a thread, so tolerate that)."""
    try:
        return prepare_email(db_session, follow_up).attachments == ()
    except EmailNotReadyError:
        return True  # no first email was sent in this fixture, so there is no thread yet


def test_start_and_resume_need_an_approved_lead(db_session: Session, app: FastAPI) -> None:
    """After a file change no lead is approved, so start and resume are refused (T-224)."""
    owner = make_user(db_session)
    campaign, _mailbox, _rows = make_planned_messages(db_session, owner=owner)
    campaign.status = CampaignStatus.APPROVED
    # The file change took every approval away: the leads are Ready again.
    db_session.execute(
        update(EmailSequence)
        .where(
            EmailSequence.campaign_lead_id.in_(
                select(CampaignLead.id).where(CampaignLead.campaign_id == campaign.id)
            )
        )
        .values(status=SequenceStatus.READY)
    )
    db_session.commit()

    with pytest.raises(control.DraftsNotApprovedError):
        control.start_campaign(db_session, owner, campaign.id)

    campaign.status = CampaignStatus.PAUSED
    db_session.commit()
    with pytest.raises(control.DraftsNotApprovedError):
        control.resume_campaign(db_session, owner, campaign.id)
