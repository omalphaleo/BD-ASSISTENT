"""Tests for the /content voice, profile and structure endpoints on a real PostgreSQL (M4-A2).

Needed because these settings steer every AI draft: only an admin may change them, every role
reads them (D-113), each real change saves a version and an audit row without the wording
(D-112), "restore default" returns one item to the built-in values, and a structure edit must
never break the fixed/AI split or the opt-out footer (D-084, D-079). Users are synthetic and sign
in through a real session cookie; the defaults are loaded with the seed function. A test that
needs a profile without wording or history blanks it itself (`_blank_size_profile`), so the
result does not depend on which profiles happen to ship with default text.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.core import make_user
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.config import get_settings
from app.content.defaults import DEFAULT_VOICE, SIZE_DEFAULTS_BY_KEY
from app.content.models import (
    ConfigType,
    ConfigVersion,
    EmailStructure,
    EmailStructureStep,
    SizeProfile,
    SizeProfileKey,
    StructureSection,
    VoiceSetting,
)
from app.content.seed_defaults import seed_defaults
from app.content.voice_profiles import PROFILE_GUIDANCE_FIELDS
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app

# Wording that must never appear in an audit row.
SECRET_TEXT = "confidential-tone-wording"

WRITE_REQUESTS: list[tuple[str, str, dict[str, object] | None]] = [
    ("patch", "/content/voice", {"tone": "x"}),
    ("post", "/content/voice/restore-default", None),
    ("patch", "/content/profiles/size/smb", {"tone": "x"}),
    ("post", "/content/profiles/size/smb/restore-default", None),
    ("patch", "/content/profiles/industry/healthcare", {"tone": "x"}),
    ("post", "/content/profiles/industry/healthcare/restore-default", None),
    ("patch", "/content/structures/first_email", {"max_words": 100}),
    ("post", "/content/structures/first_email/restore-default", None),
    ("post", "/content/voice/versions/1/restore", None),
    ("post", "/content/profiles/size/smb/versions/1/restore", None),
    ("post", "/content/profiles/industry/healthcare/versions/1/restore", None),
    ("post", "/content/structures/first_email/versions/1/restore", None),
]
READ_URLS = [
    "/content/voice",
    "/content/voice/versions",
    "/content/profiles/size",
    "/content/profiles/size/smb/versions",
    "/content/profiles/industry",
    "/content/profiles/industry/general/versions",
    "/content/structures",
    "/content/structures/first_email",
    "/content/structures/follow_up_2/versions",
]


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session."""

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


def _admin(db: Session, app: FastAPI) -> tuple[TestClient, User]:
    """A client signed in as a new admin, with the default content already seeded."""
    seed_defaults(db)
    admin = make_user(db, role=UserRole.ADMIN)
    return _client(db, app, admin), admin


def _audit_rows(db: Session, action: str) -> list[AuditLog]:
    """Every audit row of one action, oldest first."""
    return list(
        db.scalars(select(AuditLog).where(AuditLog.action == action).order_by(AuditLog.occurred_at))
    )


def _version_count(db: Session) -> int:
    """Total number of saved versions."""
    return db.scalar(select(func.count()).select_from(ConfigVersion)) or 0


def _blank_size_profile(db: Session, key: SizeProfileKey) -> None:
    """Make a seeded size profile empty with no history, as if it shipped without wording."""
    profile = db.scalars(select(SizeProfile).where(SizeProfile.key == key)).one()
    for field in PROFILE_GUIDANCE_FIELDS:
        setattr(profile, field, "")
    db.execute(
        delete(ConfigVersion).where(
            ConfigVersion.config_type == ConfigType.SIZE_PROFILE,
            ConfigVersion.config_id == profile.id,
        )
    )
    db.flush()


def _section(body: dict[str, object], name: str) -> dict[str, object]:
    """One section of a structure response, found by name."""
    sections = body["sections"]
    assert isinstance(sections, list)
    return next(section for section in sections if section["name"] == name)


# --- Permissions ---


def test_anonymous_user_gets_401_on_reads_and_403_on_writes(
    db_session: Session, app: FastAPI
) -> None:
    """Without a session a read answers 401; a write is stopped first by CSRF (403)."""
    seed_defaults(db_session)
    client = _client(db_session, app, None)

    assert client.get("/content/voice").status_code == 401
    assert client.patch("/content/voice", json={"tone": "x"}).status_code == 403


@pytest.mark.parametrize("role", [UserRole.REP, UserRole.ADMIN])
def test_every_role_can_read_every_setting(
    db_session: Session, app: FastAPI, role: UserRole
) -> None:
    """D-113: reps and admins both read the voice, profiles, structures and history."""
    seed_defaults(db_session)
    client = _client(db_session, app, make_user(db_session, role=role))

    assert [client.get(url).status_code for url in READ_URLS] == [200] * len(READ_URLS)


@pytest.mark.parametrize("role", [UserRole.REP])
@pytest.mark.parametrize(("method", "url", "body"), WRITE_REQUESTS)
def test_only_the_admin_can_write(
    db_session: Session,
    app: FastAPI,
    role: UserRole,
    method: str,
    url: str,
    body: dict[str, object] | None,
) -> None:
    """Reps get 403 on every edit and restore, and no version is saved."""
    seed_defaults(db_session)
    before = _version_count(db_session)
    client = _client(db_session, app, make_user(db_session, role=role))

    response = getattr(client, method)(url, **({"json": body} if body is not None else {}))

    assert response.status_code == 403
    assert _version_count(db_session) == before


def test_missing_defaults_answer_404(db_session: Session, app: FastAPI) -> None:
    """Before the seed has run, reading or editing a setting answers 404 with a fixed message."""
    client = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))

    assert client.get("/content/voice").status_code == 404
    assert client.get("/content/structures/first_email").status_code == 404
    response = client.patch("/content/voice", json={"tone": "x"})
    assert response.status_code == 404
    assert response.json() == {"detail": "Content setting not found"}


def test_unknown_profile_key_answers_422(db_session: Session, app: FastAPI) -> None:
    """A key that is not a size band is rejected before any lookup."""
    client, _ = _admin(db_session, app)

    assert client.patch("/content/profiles/size/tiny", json={"tone": "x"}).status_code == 422


# --- Voice ---


def test_voice_edit_changes_only_given_fields_and_saves_version_two(
    db_session: Session, app: FastAPI
) -> None:
    """Editing the tone keeps other fields, records the editor, saves v2, audits the field."""
    client, admin = _admin(db_session, app)

    response = client.patch("/content/voice", json={"tone": SECRET_TEXT})

    assert response.status_code == 200
    body = response.json()
    assert body["tone"] == SECRET_TEXT
    assert body["differentiator"] == DEFAULT_VOICE.differentiator
    assert body["updated_by"] == str(admin.id)
    versions = client.get("/content/voice/versions").json()
    assert [v["version_number"] for v in versions["versions"]] == [2, 1]
    assert versions["versions"][0]["snapshot"]["tone"] == SECRET_TEXT
    assert versions["versions"][0]["created_by"] == str(admin.id)
    rows = _audit_rows(db_session, "content_config.updated")
    assert len(rows) == 1
    assert rows[0].summary == {"kind": "voice", "version": 2, "changed_fields": ["tone"]}
    assert SECRET_TEXT not in str(rows[0].summary)


def test_voice_edit_with_no_real_change_saves_nothing(db_session: Session, app: FastAPI) -> None:
    """Sending the current value back writes no version and no audit row."""
    client, _ = _admin(db_session, app)
    before = _version_count(db_session)

    response = client.patch("/content/voice", json={"tone": DEFAULT_VOICE.tone})

    assert response.status_code == 200
    assert _version_count(db_session) == before
    assert _audit_rows(db_session, "content_config.updated") == []


def test_banned_words_are_trimmed_lowercased_and_deduplicated(
    db_session: Session, app: FastAPI
) -> None:
    """The banned list is replaced as a whole; entries are normalised and repeats dropped."""
    client, _ = _admin(db_session, app)

    response = client.patch(
        "/content/voice", json={"banned_words": ["  Guarantee ", "ACT NOW", "guarantee"]}
    )

    assert response.status_code == 200
    assert response.json()["banned_words"] == ["guarantee", "act now"]


@pytest.mark.parametrize(
    "payload",
    [
        {},  # nothing to change
        {"tone": "x" * 2001},  # over the length limit
        {"banned_words": ["fine", "  "]},  # a blank entry
        {"banned_words": ["w" * 101]},  # an entry over the limit
        {"banned_words": ["w"] * 201},  # too many entries
        {"singleton": False},  # not an editable field
    ],
)
def test_voice_edit_rejects_invalid_input(
    db_session: Session, app: FastAPI, payload: dict[str, object]
) -> None:
    """Empty, oversize and unknown-field bodies answer 422 and change nothing."""
    client, _ = _admin(db_session, app)
    before = _version_count(db_session)

    assert client.patch("/content/voice", json=payload).status_code == 422
    assert _version_count(db_session) == before


def test_voice_restore_default_resets_everything_and_saves_a_version(
    db_session: Session, app: FastAPI
) -> None:
    """Restore returns tone and banned words to the defaults; v1 already holds them, so no copy."""
    client, _ = _admin(db_session, app)
    client.patch("/content/voice", json={"tone": "changed", "banned_words": ["only-this"]})

    response = client.post("/content/voice/restore-default")

    assert response.status_code == 200
    body = response.json()
    assert body["tone"] == DEFAULT_VOICE.tone
    assert body["banned_words"] == list(DEFAULT_VOICE.banned_words)
    history = client.get("/content/voice/versions").json()
    assert [v["version_number"] for v in history["versions"]] == [2, 1]
    assert history["current_version"] == 1
    restored = _audit_rows(db_session, "content_config.restored")
    assert [row.summary for row in restored] == [{"kind": "voice", "version": 1}]


def test_voice_restore_version_returns_to_the_chosen_version(
    db_session: Session, app: FastAPI
) -> None:
    """Restoring v2 sets that wording back and marks v2 current; no copy, audit names v2."""
    client, _ = _admin(db_session, app)
    client.patch("/content/voice", json={"tone": "second", "banned_words": ["a"]})
    client.patch("/content/voice", json={"tone": "third", "banned_words": ["b"]})
    assert client.get("/content/voice/versions").json()["current_version"] == 3

    response = client.post("/content/voice/versions/2/restore")

    assert response.status_code == 200
    assert (response.json()["tone"], response.json()["banned_words"]) == ("second", ["a"])
    history = client.get("/content/voice/versions").json()
    assert [v["version_number"] for v in history["versions"]] == [3, 2, 1]
    assert history["current_version"] == 2
    restored = _audit_rows(db_session, "content_config.restored")
    assert [row.summary for row in restored] == [{"kind": "voice", "version": 2}]


def test_restore_to_values_the_history_never_held_saves_a_new_version(
    db_session: Session, app: FastAPI
) -> None:
    """History holds only an edit: restore default adds version 2 with the default values."""
    client, _ = _admin(db_session, app)
    _blank_size_profile(db_session, SizeProfileKey.SMB)
    client.patch("/content/profiles/size/smb", json={"tone": "warm"})

    client.post("/content/profiles/size/smb/restore-default")

    history = client.get("/content/profiles/size/smb/versions").json()
    assert [v["version_number"] for v in history["versions"]] == [2, 1]
    assert history["current_version"] == 2


def test_voice_switching_between_versions_never_adds_versions(
    db_session: Session, app: FastAPI
) -> None:
    """Restore v2, then default, then v2 again: the list stays at three versions."""
    client, _ = _admin(db_session, app)
    client.patch("/content/voice", json={"tone": "second"})
    client.patch("/content/voice", json={"tone": "third"})

    for restore_url in (
        "/content/voice/versions/2/restore",
        "/content/voice/restore-default",
        "/content/voice/versions/2/restore",
    ):
        assert client.post(restore_url).status_code == 200

    history = client.get("/content/voice/versions").json()
    assert [v["version_number"] for v in history["versions"]] == [3, 2, 1]
    assert history["current_version"] == 2


def test_restore_version_that_equals_the_current_values_saves_nothing(
    db_session: Session, app: FastAPI
) -> None:
    """Restoring the latest version changes nothing: no new version and no audit row."""
    client, _ = _admin(db_session, app)
    client.patch("/content/voice", json={"tone": "second"})
    before = _version_count(db_session)

    response = client.post("/content/voice/versions/2/restore")

    assert response.status_code == 200
    assert _version_count(db_session) == before
    assert _audit_rows(db_session, "content_config.restored") == []


def test_restore_unknown_version_answers_404(db_session: Session, app: FastAPI) -> None:
    """A version number the setting never had answers 404 for all four kinds."""
    client, _ = _admin(db_session, app)
    before = _version_count(db_session)
    urls = [
        "/content/voice/versions/99/restore",
        "/content/profiles/size/smb/versions/99/restore",
        "/content/profiles/industry/healthcare/versions/99/restore",
        "/content/structures/first_email/versions/99/restore",
    ]

    assert [client.post(url).status_code for url in urls] == [404] * len(urls)
    assert _version_count(db_session) == before


def test_profile_restore_version_returns_to_the_chosen_guidance(
    db_session: Session, app: FastAPI
) -> None:
    """Size and industry profiles go back to the guidance saved in v1; the range stays fixed."""
    client, _ = _admin(db_session, app)
    _blank_size_profile(db_session, SizeProfileKey.SMB)  # so that v1 is the first edit
    client.patch("/content/profiles/size/smb", json={"tone": "warm"})
    client.patch("/content/profiles/size/smb", json={"tone": "formal"})
    client.patch("/content/profiles/industry/healthcare", json={"avoid": "jargon"})
    client.patch("/content/profiles/industry/healthcare", json={"avoid": "slang"})

    size = client.post("/content/profiles/size/smb/versions/1/restore")
    industry = client.post("/content/profiles/industry/healthcare/versions/1/restore")

    assert (size.json()["tone"], size.json()["max_employees"]) == ("warm", 200)
    assert industry.json()["avoid"] == "jargon"
    restored = _audit_rows(db_session, "content_config.restored")
    assert [row.summary["kind"] for row in restored] == ["size_profile", "industry_profile"]


def test_structure_restore_version_brings_back_limits_and_sections(
    db_session: Session, app: FastAPI
) -> None:
    """After two edits, restoring v1 (the seeded layout) puts it back and marks v1 current."""
    client, _ = _admin(db_session, app)
    original = client.get("/content/structures/first_email").json()
    client.patch("/content/structures/first_email", json={"max_words": 90})
    client.patch(
        "/content/structures/first_email",
        json={"sections": [{"name": "subject", "content": "Edited subject"}]},
    )

    response = client.post("/content/structures/first_email/versions/1/restore")

    assert response.status_code == 200
    body = response.json()
    assert body["max_words"] == original["max_words"]
    assert [(s["name"], s["content"], s["max_chars"]) for s in body["sections"]] == [
        (s["name"], s["content"], s["max_chars"]) for s in original["sections"]
    ]
    versions = client.get("/content/structures/first_email/versions").json()
    assert [v["version_number"] for v in versions["versions"]] == [3, 2, 1]
    assert versions["current_version"] == 1
    restored = _audit_rows(db_session, "content_config.restored")
    assert restored[0].summary == {"kind": "email_structure", "version": 1}


def test_restore_writes_nothing_when_nothing_differs(db_session: Session, app: FastAPI) -> None:
    """Restoring an untouched voice or empty profile saves no version and no audit row."""
    client, _ = _admin(db_session, app)
    before = _version_count(db_session)

    voice = client.post("/content/voice/restore-default")
    profile = client.post("/content/profiles/size/smb/restore-default")
    structure = client.post("/content/structures/first_email/restore-default")

    assert [voice.status_code, profile.status_code, structure.status_code] == [200, 200, 200]
    assert db_session.scalars(select(VoiceSetting)).one().tone == DEFAULT_VOICE.tone
    assert _version_count(db_session) == before
    assert _audit_rows(db_session, "content_config.restored") == []


def test_empty_profile_has_no_version_until_the_first_edit(
    db_session: Session, app: FastAPI
) -> None:
    """A seeded empty profile has an empty history; the first real edit is version 1."""
    client, _ = _admin(db_session, app)
    url = "/content/profiles/industry/healthcare"  # ships without approved wording

    assert client.get(f"{url}/versions").json()["versions"] == []
    client.patch(url, json={"tone": "warm"})

    assert [v["version_number"] for v in client.get(f"{url}/versions").json()["versions"]] == [1]


# --- Size and industry profiles ---


def test_size_profile_edit_changes_guidance_but_never_the_range(
    db_session: Session, app: FastAPI
) -> None:
    """Guidance text is editable; the employee range and key are not (extra field answers 422)."""
    client, _ = _admin(db_session, app)

    ok = client.patch("/content/profiles/size/smb", json={"pain_points": "Spreadsheets everywhere"})
    bad = client.patch("/content/profiles/size/smb", json={"max_employees": 500})

    assert ok.status_code == 200
    assert ok.json()["pain_points"] == "Spreadsheets everywhere"
    assert (ok.json()["min_employees"], ok.json()["max_employees"]) == (1, 200)
    assert bad.status_code == 422
    listing = client.get("/content/profiles/size").json()["profiles"]
    assert [p["key"] for p in listing] == ["smb", "mid_market", "enterprise"]


def test_size_profile_restore_returns_default_guidance_and_audits(
    db_session: Session, app: FastAPI
) -> None:
    """Restore puts the default guidance back, points at seeded version 1 again and audits it."""
    client, _ = _admin(db_session, app)
    client.patch("/content/profiles/size/enterprise", json={"avoid": "jargon", "tone": "formal"})

    response = client.post("/content/profiles/size/enterprise/restore-default")

    assert response.status_code == 200
    default = SIZE_DEFAULTS_BY_KEY[SizeProfileKey.ENTERPRISE]
    assert (response.json()["avoid"], response.json()["tone"]) == (default.avoid, default.tone)
    versions = client.get("/content/profiles/size/enterprise/versions").json()
    # The default values are already version 1, so that version is reused, not copied.
    assert [v["version_number"] for v in versions["versions"]] == [2, 1]
    assert versions["current_version"] == 1
    restored = _audit_rows(db_session, "content_config.restored")
    assert restored[0].summary == {"kind": "size_profile", "version": 1}


def test_industry_profiles_list_in_agreed_order_with_general_last(
    db_session: Session, app: FastAPI
) -> None:
    """The seven industry profiles come back as Manufacturing .. IT/Services, then General."""
    client, _ = _admin(db_session, app)

    keys = [p["key"] for p in client.get("/content/profiles/industry").json()["profiles"]]

    assert keys == [
        "manufacturing",
        "real_estate",
        "retail",
        "hospitality",
        "healthcare",
        "it_services",
        "general",
    ]


def test_industry_profile_edit_and_history(db_session: Session, app: FastAPI) -> None:
    """Editing an industry profile saves its first version, holding the new text."""
    client, _ = _admin(db_session, app)

    response = client.patch(
        "/content/profiles/industry/healthcare", json={"offerings": "Health Cloud rollout"}
    )

    assert response.status_code == 200
    latest = client.get("/content/profiles/industry/healthcare/versions").json()["versions"][0]
    assert latest["version_number"] == 1
    assert latest["snapshot"]["offerings"] == "Health Cloud rollout"
    assert latest["snapshot"]["key"] == "healthcare"


def test_profile_empty_text_is_allowed_to_clear_a_field(db_session: Session, app: FastAPI) -> None:
    """An empty string clears a guidance field (it is a value, not 'not given')."""
    client, _ = _admin(db_session, app)
    client.patch("/content/profiles/industry/general", json={"tone": "warm"})

    response = client.patch("/content/profiles/industry/general", json={"tone": ""})

    assert response.status_code == 200
    assert response.json()["tone"] == ""


# --- Structures ---


def test_structure_edit_changes_ai_text_and_limits_and_saves_a_snapshot(
    db_session: Session, app: FastAPI
) -> None:
    """An AI section's text and limit and the word limits change; the snapshot keeps sections."""
    client, _ = _admin(db_session, app)

    response = client.patch(
        "/content/structures/first_email",
        json={
            "max_words": 110,
            "sections": [
                {"name": "subject", "content": "Short, specific subject.", "max_chars": 50}
            ],
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["max_words"] == 110
    assert _section(body, "subject")["content"] == "Short, specific subject."
    assert _section(body, "subject")["max_chars"] == 50
    latest = client.get("/content/structures/first_email/versions").json()["versions"][0]
    assert latest["version_number"] == 2
    assert len(latest["snapshot"]["sections"]) == 8
    audit = _audit_rows(db_session, "content_config.updated")[0]
    assert audit.summary == {
        "kind": "email_structure",
        "version": 2,
        "changed_fields": ["max_words", "section:subject"],
    }


def test_structure_edit_can_change_fixed_text_with_known_placeholders(
    db_session: Session, app: FastAPI
) -> None:
    """Fixed text may be reworded when it only uses the composer's placeholders."""
    client, _ = _admin(db_session, app)

    response = client.patch(
        "/content/structures/follow_up_1",
        json={"sections": [{"name": "greeting", "content": "Hello {first_name},"}]},
    )

    assert response.status_code == 200
    assert _section(response.json(), "greeting")["content"] == "Hello {first_name},"


@pytest.mark.parametrize(
    "section",
    [
        {"name": "nope", "content": "x"},  # no such section: sections are never added
        {"name": "greeting", "content": "Hi {company},"},  # unknown placeholder
        {"name": "greeting", "content": "Hi {first_name"},  # stray brace
        {"name": "greeting", "content": "Hi first_name}"},  # stray closing brace
        {"name": "greeting", "max_chars": 10},  # a fixed section has no limit
        {"name": "greeting", "is_optional": True},  # a fixed section cannot be optional
        {"name": "footer", "content": "Alphaleo Technologies."},  # footer loses the opt-out line
    ],
)
def test_structure_edit_rejects_rule_breaks_and_changes_nothing(
    db_session: Session, app: FastAPI, section: dict[str, object]
) -> None:
    """Each rule break answers 422 with a fixed message, and no version or audit row is written."""
    client, _ = _admin(db_session, app)
    before = _version_count(db_session)

    response = client.patch("/content/structures/first_email", json={"sections": [section]})

    assert response.status_code == 422
    assert "{" not in response.json()["detail"]  # fixed text, never an echo of the input
    assert _version_count(db_session) == before
    assert _audit_rows(db_session, "content_config.updated") == []


def test_footer_may_be_reworded_while_it_keeps_the_unsubscribe_word(
    db_session: Session, app: FastAPI
) -> None:
    """The footer guard is case-insensitive and accepts any wording that keeps the word."""
    client, _ = _admin(db_session, app)

    response = client.patch(
        "/content/structures/first_email",
        json={"sections": [{"name": "footer", "content": "Alphaleo. UNSUBSCRIBE by replying."}]},
    )

    assert response.status_code == 200


def test_a_request_with_one_bad_section_applies_none_of_them(
    db_session: Session, app: FastAPI
) -> None:
    """A valid change next to an invalid one is rejected as a whole; the valid one is not kept."""
    client, _ = _admin(db_session, app)

    response = client.patch(
        "/content/structures/first_email",
        json={
            "sections": [
                {"name": "opening", "content": "A perfectly fine instruction."},
                {"name": "greeting", "content": "Hi {bad},"},
            ]
        },
    )

    assert response.status_code == 422
    db_session.expire_all()
    opening = db_session.scalars(
        select(StructureSection).where(StructureSection.name == "opening")
    ).one()
    assert opening.content != "A perfectly fine instruction."


@pytest.mark.parametrize(
    "payload",
    [
        {"min_words": 130},  # above the stored maximum of 120
        {"max_words": 60},  # below the stored minimum of 80
        {"sections": [{"name": "subject", "content": "a"}, {"name": "subject", "content": "b"}]},
        {"sections": [{"name": "greeting", "kind": "ai"}]},  # switching kind is not allowed
        {"sections": [{"name": "greeting", "position": 3}]},  # reordering is not allowed
        {"sections": [{"name": "greeting"}]},  # entry that changes nothing
        {"max_words": 0},
        {"sections": [{"name": "subject", "content": "   "}]},  # blank text
        {"name": "Renamed"},  # structure name is not editable
        {},
    ],
)
def test_structure_edit_rejects_invalid_requests(
    db_session: Session, app: FastAPI, payload: dict[str, object]
) -> None:
    """Bad word limits, repeated names, kind or position changes and empty bodies answer 422."""
    client, _ = _admin(db_session, app)
    before = _version_count(db_session)

    assert client.patch("/content/structures/first_email", json=payload).status_code == 422
    assert _version_count(db_session) == before


def test_structure_edit_with_no_real_change_saves_nothing(
    db_session: Session, app: FastAPI
) -> None:
    """Sending the current word limit back writes no version and no audit row."""
    client, _ = _admin(db_session, app)
    before = _version_count(db_session)

    response = client.patch("/content/structures/first_email", json={"max_words": 120})

    assert response.status_code == 200
    assert _version_count(db_session) == before


def test_structure_restore_default_rebuilds_the_default_layout(
    db_session: Session, app: FastAPI
) -> None:
    """After edits, restore returns limits and sections to the defaults; seeded v1 is reused."""
    client, _ = _admin(db_session, app)
    client.patch(
        "/content/structures/first_email",
        json={"max_words": 100, "sections": [{"name": "opening", "content": "Changed."}]},
    )

    response = client.post("/content/structures/first_email/restore-default")

    assert response.status_code == 200
    body = response.json()
    assert (body["min_words"], body["max_words"]) == (80, 120)
    assert [s["position"] for s in body["sections"]] == list(range(1, 9))
    assert "1 to 2 sentences" in _section(body, "opening")["content"]
    versions = client.get("/content/structures/first_email/versions").json()["versions"]
    assert [v["version_number"] for v in versions] == [2, 1]
    restored = _audit_rows(db_session, "content_config.restored")
    assert restored[0].summary["kind"] == "email_structure"
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(StructureSection)
            .join(EmailStructure, EmailStructure.id == StructureSection.structure_id)
            .where(EmailStructure.step == EmailStructureStep.FIRST_EMAIL)
        )
        == 8
    )


def test_structures_list_in_sequence_order(db_session: Session, app: FastAPI) -> None:
    """The list answers first email, follow-up 1, follow-up 2 with their sections."""
    client, _ = _admin(db_session, app)

    structures = client.get("/content/structures").json()["structures"]

    assert [s["step"] for s in structures] == ["first_email", "follow_up_1", "follow_up_2"]
    assert [len(s["sections"]) for s in structures] == [8, 5, 5]


def test_audit_rows_never_hold_the_edited_wording(db_session: Session, app: FastAPI) -> None:
    """Across voice, profile and structure edits no audit summary contains the secret wording."""
    client, _ = _admin(db_session, app)
    client.patch("/content/voice", json={"tone": SECRET_TEXT})
    client.patch("/content/profiles/size/smb", json={"avoid": SECRET_TEXT})
    client.patch(
        "/content/structures/first_email",
        json={"sections": [{"name": "opening", "content": SECRET_TEXT}]},
    )

    rows = _audit_rows(db_session, "content_config.updated")

    assert len(rows) == 3
    assert all(SECRET_TEXT not in str(row.summary) for row in rows)


def test_industry_restore_default_returns_the_approved_wording(
    db_session: Session, app: FastAPI
) -> None:
    """An edited Manufacturing profile resets to the approved default text, not to empty."""
    from app.content.defaults import INDUSTRY_DEFAULTS_BY_KEY
    from app.content.models import IndustryProfileKey

    client, _ = _admin(db_session, app)
    client.patch("/content/profiles/industry/manufacturing", json={"tone": "edited tone"})

    body = client.post("/content/profiles/industry/manufacturing/restore-default").json()

    expected = INDUSTRY_DEFAULTS_BY_KEY[IndustryProfileKey.MANUFACTURING]
    assert body["tone"] == expected.tone
    assert body["example_phrases"] == expected.example_phrases
    assert body["pain_points"].startswith("Leads, RFQs, and enquiries")
