"""Tests for the built-in content defaults and the idempotent seed (M4-A2, D-084, D-085, D-112).

Needed because "restore default" and the editing screens depend on the voice, the three size
profiles, the seven industry profiles and the three structures existing with exactly the approved
wording, and because the seed must never overwrite an admin's edits. Runs on a real PostgreSQL;
all data is synthetic.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.content.defaults import (
    ALLOWED_FIXED_TOKENS,
    DEFAULT_STRUCTURES,
    FOOTER_REQUIRED_WORD,
    FOOTER_SECTION_NAME,
    SIZE_DEFAULTS_BY_KEY,
    TOKEN_PATTERN,
)
from app.content.models import (
    ConfigType,
    ConfigVersion,
    EmailStructure,
    EmailStructureStep,
    IndustryProfile,
    SectionKind,
    SizeProfile,
    SizeProfileKey,
    StructureSection,
    VoiceSetting,
)
from app.content.seed_defaults import seed_defaults
from app.leads.reference_data import NAICS_SECTORS


def _count(db: Session, model: type) -> int:
    """Number of rows in a table."""
    return db.scalar(select(func.count()).select_from(model)) or 0


def test_seed_creates_everything_with_version_one(db_session: Session) -> None:
    """First run: 1 voice, 3 size, 6 industry profiles, 3 structures; only non-empty ones get v1."""
    result = seed_defaults(db_session)

    assert (
        result.voice_added,
        result.size_profiles_added,
        result.industry_profiles_added,
        result.structures_added,
    ) == (1, 3, 6, 3)  # Retail already exists: migration 0021 created it
    assert _count(db_session, VoiceSetting) == 1
    assert _count(db_session, SizeProfile) == 3
    assert _count(db_session, IndustryProfile) == 7
    assert _count(db_session, EmailStructure) == 3
    versions = list(db_session.scalars(select(ConfigVersion)))
    # the voice, 3 structures, 3 size profiles and the 4 industries with default wording
    assert len(versions) == 11
    assert {version.version_number for version in versions} == {1}
    assert all(version.created_by is None for version in versions)


def test_seed_twice_adds_nothing_and_keeps_admin_edits(db_session: Session) -> None:
    """A repeat run adds nothing and does not overwrite an edited voice tone."""
    seed_defaults(db_session)
    voice = db_session.scalars(select(VoiceSetting)).one()
    voice.tone = "edited by an admin"
    db_session.flush()
    versions_before = _count(db_session, ConfigVersion)

    second = seed_defaults(db_session)

    assert (
        second.voice_added,
        second.size_profiles_added,
        second.industry_profiles_added,
        second.structures_added,
    ) == (0, 0, 0, 0)
    assert db_session.scalars(select(VoiceSetting)).one().tone == "edited by an admin"
    assert _count(db_session, ConfigVersion) == versions_before


def test_voice_default_holds_only_documented_wording(db_session: Session) -> None:
    """Voice company description, differentiator, tone and banned phrase are the fixed defaults."""
    seed_defaults(db_session)

    voice = db_session.scalars(select(VoiceSetting)).one()

    assert voice.tone == "Clear, practical, peer-to-peer."
    assert "Salesforce expertise" in voice.differentiator
    assert voice.banned_words == ["guarantee 100%"]
    assert voice.company_description.startswith("Alphaleo is a technology consulting")


def test_size_bands_follow_d085_and_carry_default_guidance(db_session: Session) -> None:
    """SMB 1-200, mid-market 201-1,000, enterprise 1,001+; each has its approved guidance."""
    seed_defaults(db_session)

    profiles = {profile.key: profile for profile in db_session.scalars(select(SizeProfile))}

    smb = profiles[SizeProfileKey.SMB]
    assert (smb.min_employees, smb.max_employees) == (1, 200)
    mid = profiles[SizeProfileKey.MID_MARKET]
    assert (mid.min_employees, mid.max_employees) == (201, 1000)
    enterprise = profiles[SizeProfileKey.ENTERPRISE]
    assert (enterprise.min_employees, enterprise.max_employees) == (1001, None)
    for profile in profiles.values():
        default = SIZE_DEFAULTS_BY_KEY[profile.key]
        assert profile.pain_points == default.pain_points != ""
        assert profile.offerings == default.offerings != ""
        assert profile.tone == default.tone != ""
        assert profile.avoid == default.avoid != ""
        assert profile.example_phrases == default.example_phrases != ""
    assert smb.tone.startswith("Friendly, practical")
    assert enterprise.tone.startswith("Formal, strategic")


def test_structures_follow_d084(db_session: Session) -> None:
    """Word limits, section order and fixed/AI split match D-084 for all three emails."""
    seed_defaults(db_session)

    structures = {s.step: s for s in db_session.scalars(select(EmailStructure))}
    first = structures[EmailStructureStep.FIRST_EMAIL]
    assert (first.min_words, first.max_words) == (80, 120)
    assert structures[EmailStructureStep.FOLLOW_UP_1].max_words == 70
    assert structures[EmailStructureStep.FOLLOW_UP_2].max_words == 50

    def layout(step: EmailStructureStep) -> list[tuple[str, SectionKind]]:
        rows = db_session.scalars(
            select(StructureSection)
            .where(StructureSection.structure_id == structures[step].id)
            .order_by(StructureSection.position)
        )
        return [(row.name, row.kind) for row in rows]

    fixed, ai = SectionKind.FIXED, SectionKind.AI
    assert layout(EmailStructureStep.FIRST_EMAIL) == [
        ("subject", ai),
        ("greeting", fixed),
        ("opening", ai),
        ("relevance", ai),
        ("proof_point", ai),
        ("call_to_action", fixed),
        ("signature", fixed),
        ("footer", fixed),
    ]
    assert layout(EmailStructureStep.FOLLOW_UP_1) == [
        ("greeting", fixed),
        ("body", ai),
        ("call_to_action", fixed),
        ("signature", fixed),
        ("footer", fixed),
    ]
    assert layout(EmailStructureStep.FOLLOW_UP_2) == [
        ("greeting", fixed),
        ("close", ai),
        ("closing_line", fixed),
        ("signature", fixed),
        ("footer", fixed),
    ]


def test_subject_is_ai_written_with_a_60_character_limit(db_session: Session) -> None:
    """The first email's subject is an AI section limited to 60 characters (D-084)."""
    seed_defaults(db_session)

    subject = db_session.scalars(
        select(StructureSection).where(StructureSection.name == "subject")
    ).one()

    assert subject.kind is SectionKind.AI
    assert subject.max_chars == 60


def test_only_the_proof_point_is_optional(db_session: Session) -> None:
    """Of all default sections only the proof point is optional (approved KB content only)."""
    seed_defaults(db_session)

    optional = db_session.scalars(
        select(StructureSection.name).where(StructureSection.is_optional.is_(True))
    ).all()

    assert optional == ["proof_point"]


def test_every_default_footer_keeps_the_unsubscribe_line() -> None:
    """D-079: each structure's default footer contains the unsubscribe word."""
    for structure in DEFAULT_STRUCTURES:
        footer = next(s for s in structure.sections if s.name == FOOTER_SECTION_NAME)
        assert FOOTER_REQUIRED_WORD in footer.content.lower()


def test_default_footer_wording_is_the_click_unsubscribe_sentence() -> None:
    """T-529: each default footer reads "To opt out, click Unsubscribe." (the word is linked)."""
    for structure in DEFAULT_STRUCTURES:
        footer = next(s for s in structure.sections if s.name == FOOTER_SECTION_NAME)
        assert footer.content == "Alphaleo Technologies. To opt out, click Unsubscribe."


def test_default_fixed_text_uses_only_known_placeholders() -> None:
    """Every {token} in a default fixed section is one the composer knows."""
    for structure in DEFAULT_STRUCTURES:
        for section in structure.sections:
            if section.kind is SectionKind.FIXED:
                assert set(TOKEN_PATTERN.findall(section.content)) <= ALLOWED_FIXED_TOKENS


def test_section_positions_are_one_based_and_names_are_unique() -> None:
    """Each default structure numbers sections 1..n and names them uniquely."""
    for structure in DEFAULT_STRUCTURES:
        assert [s.position for s in structure.sections] == list(
            range(1, len(structure.sections) + 1)
        )
        names = [s.name for s in structure.sections]
        assert len(names) == len(set(names))


def test_industry_mapping_names_are_real_naics_sectors() -> None:
    """Every sector name the industry mapping uses exists in the NAICS list (D-076)."""
    from app.content.guidance import INDUSTRY_PROFILE_BY_SECTOR

    sector_names = {name for _, name in NAICS_SECTORS}

    assert set(INDUSTRY_PROFILE_BY_SECTOR) <= sector_names


def test_config_version_type_names_are_stable() -> None:
    """The five snapshot kinds the services write exist as ConfigType values (T-523 added one)."""
    assert {kind.value for kind in ConfigType} == {
        "voice",
        "size_profile",
        "industry_profile",
        "email_structure",
        "company_profile",
    }


def test_default_ai_section_instructions_forbid_duplicate_greetings(db_session: Session) -> None:
    """Opening, Follow-up 1 body and Follow-up 2 close forbid greetings; follow-ups forbid CTAs."""
    seed_defaults(db_session)
    by_step_and_name = {
        (structure.step, section.name): section.content
        for structure in db_session.scalars(select(EmailStructure))
        for section in db_session.scalars(
            select(StructureSection).where(StructureSection.structure_id == structure.id)
        )
    }

    opening = by_step_and_name[(EmailStructureStep.FIRST_EMAIL, "opening")]
    fu1_body = by_step_and_name[(EmailStructureStep.FOLLOW_UP_1, "body")]
    fu2_close = by_step_and_name[(EmailStructureStep.FOLLOW_UP_2, "close")]

    assert "Do not include a greeting or salutation" in opening
    assert "fixed section" in opening
    for text in (fu1_body, fu2_close):
        assert "Do not start with a greeting or salutation" in text
        assert "do not add a call to action or signature" in text
