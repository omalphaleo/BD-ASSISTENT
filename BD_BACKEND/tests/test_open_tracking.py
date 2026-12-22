"""Tests of email open tracking, option A: token, tracked logo, public route, settings (T-629).

Needed because the tracker is a public, unauthenticated route that writes to the database: the
token must be unforgeable and carry no lead data, the route must always answer with the logo
(never reveal which tokens exist), only genuine tokens may create rows, the logo of the email must
carry the tracked address only when tracking is on, and the settings must fail fast when tracking
is on but misconfigured. Token and settings tests need no database; the route and model tests run
against real PostgreSQL. All data is synthetic.
"""

import uuid
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from test_mail_models import _queued_message, _thread

from app.config import OPEN_TRACKING_SECRET_MIN_LENGTH, Settings
from app.core.models import User
from app.db import get_session
from app.leads.models import Person
from app.mail import open_tracking_api
from app.mail.models import OpenClientKind, OutreachMessageOpen
from app.mail.open_tracking import classify_client, record_open
from app.mail.rendering import (
    OPEN_TOKEN_LENGTH,
    build_email,
    open_tracking_logo_url,
    sign_open_token,
    verify_open_token,
)
from app.mail.signature import SignatureData
from app.main import app as real_app
from app.outreach.models import OutreachMessage

SECRET = "s" * OPEN_TRACKING_SECRET_MIN_LENGTH
OTHER_SECRET = "t" * OPEN_TRACKING_SECRET_MIN_LENGTH
BASE_URL = "https://api.alphaleo.example"
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0) Outlook/16.0"
BODY = "Hi Ada,\n\nA short opening.\n\nSam Rivera\nAlphaleo\n\nTo opt out, click Unsubscribe."
SIGNATURE = SignatureData(rep_name="Sam Rivera", title_line="BD Manager - Alphaleo")
LOGO_FILE = Path(__file__).parents[1] / "app" / "mail" / "assets" / "alphaleo-logo.png"


def _settings(**overrides: object) -> Settings:
    """A Settings object for the synthetic database URL with the given overrides."""
    return Settings(database_url="postgresql+psycopg://x:y@localhost/z", **overrides)  # type: ignore[arg-type]


# ---------- token ----------


def test_token_round_trip_returns_the_same_id() -> None:
    """A signed token verifies with the same secret and gives back the queue row id."""
    message_id = uuid.uuid4()
    token = sign_open_token(message_id, SECRET)
    assert len(token) == OPEN_TOKEN_LENGTH
    assert verify_open_token(token, SECRET) == message_id


def test_token_is_repeatable_and_url_safe() -> None:
    """The same row always gets the same token (retry-safe), made of URL-safe characters only."""
    message_id = uuid.uuid4()
    token = sign_open_token(message_id, SECRET)
    assert token == sign_open_token(message_id, SECRET)
    assert all(char.isalnum() or char in "-_" for char in token)


def test_token_with_the_wrong_secret_is_rejected() -> None:
    """A token signed with another secret does not verify (None, no exception)."""
    token = sign_open_token(uuid.uuid4(), SECRET)
    assert verify_open_token(token, OTHER_SECRET) is None


def test_tampered_token_is_rejected() -> None:
    """Swapping the id part for another id keeps the old signature and so fails."""
    genuine = sign_open_token(uuid.uuid4(), SECRET)
    forged = sign_open_token(uuid.uuid4(), SECRET)[:22] + genuine[22:]
    assert verify_open_token(forged, SECRET) is None


@pytest.mark.parametrize("token", ["", "abc", "!" * OPEN_TOKEN_LENGTH, "A" * 200])
def test_garbage_tokens_return_none_without_raising(token: str) -> None:
    """Empty, short, wrong-alphabet and over-long tokens give None, never an error."""
    assert verify_open_token(token, SECRET) is None


def test_token_holds_no_readable_lead_data() -> None:
    """The token is only the id bytes and a signature: the readable UUID text is not in it."""
    message_id = uuid.uuid4()
    token = sign_open_token(message_id, SECRET)
    assert str(message_id) not in token
    assert message_id.hex not in token


def test_tracked_logo_url_shape() -> None:
    """The logo address is base + /t/o/ + token + .png, with a trailing slash on base tolerated."""
    message_id = uuid.uuid4()
    token = sign_open_token(message_id, SECRET)
    expected = f"{BASE_URL}/t/o/{token}.png"
    assert open_tracking_logo_url(BASE_URL, message_id, SECRET) == expected
    assert open_tracking_logo_url(BASE_URL + "/", message_id, SECRET) == expected


# ---------- rendering ----------


def _build(**overrides: object) -> str:
    """The HTML of a finished email built with the synthetic body and signature."""
    kwargs: dict[str, object] = {
        "mailbox_id": uuid.uuid4(),
        "mailbox_address": "rep@alphaleo.example",
        "to_address": "ada@acme.example",
        "subject": "Hello",
        "body_text": BODY,
        "message_id": "<id@alphaleo.example>",
        "match_token": "match",
        "conversation_id": "conv",
        "signature": SIGNATURE,
    }
    kwargs.update(overrides)
    return build_email(**kwargs).html_body  # type: ignore[arg-type]


def test_email_logo_uses_the_tracked_address_when_given() -> None:
    """With a tracked address the signature logo <img> points at it and nowhere else."""
    url = open_tracking_logo_url(BASE_URL, uuid.uuid4(), SECRET)
    html_body = _build(open_tracking_logo_url=url)
    assert f'src="{url}"' in html_body
    assert html_body.count("<img") == 1  # option A: no separate 1x1 pixel


def test_email_has_no_tracker_when_tracking_is_off() -> None:
    """Without a tracked address the email keeps the profile's logo and has no /t/o/ link."""
    html_body = _build(signature=replace(SIGNATURE, logo_url="https://x.example/logo.png"))
    assert "/t/o/" not in html_body
    assert 'src="https://x.example/logo.png"' in html_body


def test_email_without_a_signature_carries_no_tracker() -> None:
    """No signature block means no logo, so a tracked address has nowhere to go."""
    url = open_tracking_logo_url(BASE_URL, uuid.uuid4(), SECRET)
    assert "/t/o/" not in _build(signature=None, open_tracking_logo_url=url)


# ---------- client classification ----------


@pytest.mark.parametrize(
    ("user_agent", "expected"),
    [
        ("Mozilla/5.0 (Windows NT 5.1) GoogleImageProxy", OpenClientKind.PROXY),
        ("YahooMailProxy; https://help.yahoo.com", OpenClientKind.PROXY),
        ("python-requests/2.31", OpenClientKind.BOT),
        ("Mozilla/5.0 (compatible; Googlebot/2.1)", OpenClientKind.BOT),
        ("", OpenClientKind.BOT),
        (None, OpenClientKind.BOT),
        (BROWSER_UA, OpenClientKind.OTHER),
    ],
)
def test_classify_client(user_agent: str | None, expected: OpenClientKind) -> None:
    """Known proxies and automated clients are labelled; an ordinary mail client is "other"."""
    assert classify_client(user_agent) == expected


# ---------- settings ----------


def test_tracking_is_off_by_default_and_needs_no_other_setting() -> None:
    """With nothing set, tracking is disabled and startup validation passes."""
    settings = _settings()
    assert settings.open_tracking_enabled is False


def test_blank_tracking_values_are_read_as_unset() -> None:
    """Empty .env entries for the base URL and secret mean "not set", not an error."""
    settings = _settings(open_tracking_base_url=" ", open_tracking_secret="")
    assert settings.open_tracking_base_url is None
    assert settings.open_tracking_secret is None


def test_enabled_tracking_with_valid_values_passes() -> None:
    """Enabled with an https origin and a long secret is accepted."""
    settings = _settings(
        open_tracking_enabled=True, open_tracking_base_url=BASE_URL, open_tracking_secret=SECRET
    )
    assert settings.open_tracking_enabled is True


@pytest.mark.parametrize(
    "overrides",
    [
        {},  # both missing
        {"open_tracking_base_url": BASE_URL},  # secret missing
        {"open_tracking_secret": SECRET},  # base URL missing
        {"open_tracking_base_url": "http://api.example", "open_tracking_secret": SECRET},
        {"open_tracking_base_url": BASE_URL + "/api", "open_tracking_secret": SECRET},
        {"open_tracking_base_url": "https://u:p@api.example", "open_tracking_secret": SECRET},
        {"open_tracking_base_url": BASE_URL, "open_tracking_secret": "short"},
    ],
)
def test_enabled_tracking_with_bad_values_fails_fast(overrides: dict[str, str]) -> None:
    """Enabled without a base URL or secret, or with http, a path, credentials or a short
    secret, stops startup; the error never contains the secret.
    """
    with pytest.raises(ValidationError) as error:
        _settings(open_tracking_enabled=True, **overrides)
    assert "short" not in str(error.value) or "at least" in str(error.value)
    assert SECRET not in str(error.value)


# ---------- recording and route ----------


@pytest.fixture
def queued_message(db_session: Session, user: User, person: Person) -> OutreachMessage:
    """A synthetic queue row, standing in for an email that was sent."""
    message, _address = _queued_message(db_session, user, person, _thread(db_session, user, person))
    return message


def _count_opens(db_session: Session, message: OutreachMessage) -> int:
    """How many open rows exist for the queue row."""
    return (
        db_session.scalar(
            select(func.count()).where(OutreachMessageOpen.outreach_message_id == message.id)
        )
        or 0
    )


def test_record_open_stores_a_row_with_the_client_kind(
    db_session: Session, queued_message: OutreachMessage
) -> None:
    """A genuine token adds one row, labelled from the User-Agent, with the time from the clock."""
    token = sign_open_token(queued_message.id, SECRET)
    opened = record_open(db_session, token, SECRET, "GoogleImageProxy")
    assert opened is not None
    assert opened.client_kind == OpenClientKind.PROXY
    assert opened.opened_at is not None
    assert _count_opens(db_session, queued_message) == 1


def test_record_open_ignores_a_forged_or_unknown_token(
    db_session: Session, queued_message: OutreachMessage
) -> None:
    """A wrong-secret token and a validly signed token of a missing queue row add nothing."""
    assert (
        record_open(db_session, sign_open_token(queued_message.id, OTHER_SECRET), SECRET, None)
        is None
    )
    assert record_open(db_session, sign_open_token(uuid.uuid4(), SECRET), SECRET, None) is None
    assert _count_opens(db_session, queued_message) == 0


def test_deleting_the_queue_row_deletes_its_opens(
    db_session: Session, queued_message: OutreachMessage
) -> None:
    """Opens cascade with their queue row, so erase-person (D-099) leaves none behind."""
    record_open(db_session, sign_open_token(queued_message.id, SECRET), SECRET, BROWSER_UA)
    db_session.delete(queued_message)
    db_session.flush()
    assert db_session.scalar(select(func.count()).select_from(OutreachMessageOpen)) == 0


@pytest.fixture
def client(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """A client of the real app on the test session, with tracking enabled.

    Stands in for the production settings: the route reads get_settings, replaced here so no
    environment is needed. commit() is turned into flush() so the test's rollback still cleans up.
    """
    settings = _settings(
        open_tracking_enabled=True, open_tracking_base_url=BASE_URL, open_tracking_secret=SECRET
    )
    monkeypatch.setattr(open_tracking_api, "get_settings", lambda: settings)
    monkeypatch.setattr(db_session, "commit", db_session.flush)
    real_app.dependency_overrides[get_session] = lambda: db_session
    yield TestClient(real_app)
    real_app.dependency_overrides.clear()


def _assert_logo_response(response: object) -> None:
    """The response is always the bundled PNG with the no-store header."""
    assert response.status_code == 200  # type: ignore[attr-defined]
    assert response.headers["content-type"] == "image/png"  # type: ignore[attr-defined]
    assert response.headers["cache-control"] == "no-store"  # type: ignore[attr-defined]
    assert response.content == LOGO_FILE.read_bytes()  # type: ignore[attr-defined]


def test_route_serves_the_logo_and_records_the_open(
    client: TestClient, db_session: Session, queued_message: OutreachMessage
) -> None:
    """A genuine token: 200 image/png, no-store, the real logo bytes, and one open row."""
    token = sign_open_token(queued_message.id, SECRET)
    response = client.get(f"/t/o/{token}.png", headers={"User-Agent": BROWSER_UA})
    _assert_logo_response(response)
    assert _count_opens(db_session, queued_message) == 1


def test_route_counts_every_load(
    client: TestClient, db_session: Session, queued_message: OutreachMessage
) -> None:
    """Two loads of the same logo give two rows (repeat opens are kept)."""
    path = f"/t/o/{sign_open_token(queued_message.id, SECRET)}.png"
    client.get(path)
    client.get(path)
    assert _count_opens(db_session, queued_message) == 2


@pytest.mark.parametrize("token", ["garbage", "x" * OPEN_TOKEN_LENGTH, "a" * 500])
def test_route_answers_a_bad_token_with_the_same_image(client: TestClient, token: str) -> None:
    """A forged or malformed token still gets the identical 200 image (nothing is revealed)."""
    _assert_logo_response(client.get(f"/t/o/{token}.png"))


def test_route_with_a_wrong_signature_records_nothing(
    client: TestClient, db_session: Session, queued_message: OutreachMessage
) -> None:
    """A token signed with another secret returns the image but adds no row."""
    token = sign_open_token(queued_message.id, OTHER_SECRET)
    _assert_logo_response(client.get(f"/t/o/{token}.png"))
    assert _count_opens(db_session, queued_message) == 0


def test_route_records_nothing_when_tracking_is_off(
    client: TestClient,
    db_session: Session,
    queued_message: OutreachMessage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With OPEN_TRACKING_ENABLED off a genuine token still gets the logo but no row."""
    monkeypatch.setattr(open_tracking_api, "get_settings", lambda: _settings())
    token = sign_open_token(queued_message.id, SECRET)
    _assert_logo_response(client.get(f"/t/o/{token}.png"))
    assert _count_opens(db_session, queued_message) == 0


def test_route_still_returns_the_logo_when_the_database_write_fails(
    client: TestClient, queued_message: OutreachMessage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A database error while recording is swallowed: the lead still gets the image (200)."""

    def failing_record(*_args: object, **_kwargs: object) -> None:
        raise SQLAlchemyError("simulated")

    monkeypatch.setattr(open_tracking_api, "record_open", failing_record)
    token = sign_open_token(queued_message.id, SECRET)
    _assert_logo_response(client.get(f"/t/o/{token}.png"))
