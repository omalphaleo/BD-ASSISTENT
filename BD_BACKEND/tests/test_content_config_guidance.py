"""Tests for resolve_profiles(): picking profiles and merging guidance (M4-A2, D-085).

Needed because every AI draft is written from the merged voice, size and industry guidance, and
the merge rules are approved decisions: tone from the most specific non-empty layer (industry,
then size, then voice), the other texts combined industry first so a safety wording is never
dropped, banned words always from the voice, a lead with no employee count gets no size profile,
and every non-listed industry gets General. Runs on a real PostgreSQL; all data is synthetic.
"""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.content.guidance import (
    INDUSTRY_PROFILE_BY_SECTOR,
    LAYER_SEPARATOR,
    pick_industry_key,
    pick_size_key,
    resolve_profiles,
)
from app.content.models import (
    IndustryProfile,
    IndustryProfileKey,
    SizeProfile,
    SizeProfileKey,
    VoiceSetting,
)
from app.content.seed_defaults import seed_defaults


def _industry(db: Session, key: IndustryProfileKey) -> IndustryProfile:
    """The seeded industry profile with this key."""
    return db.scalars(select(IndustryProfile).where(IndustryProfile.key == key)).one()


def _size(db: Session, key: SizeProfileKey) -> SizeProfile:
    """The seeded size profile with this key."""
    return db.scalars(select(SizeProfile).where(SizeProfile.key == key)).one()


@pytest.mark.parametrize(
    ("industry", "expected"),
    [
        ("Manufacturing", IndustryProfileKey.MANUFACTURING),
        ("Real Estate and Rental and Leasing", IndustryProfileKey.REAL_ESTATE),
        ("Accommodation and Food Services", IndustryProfileKey.HOSPITALITY),
        ("Health Care and Social Assistance", IndustryProfileKey.HEALTHCARE),
        ("Information", IndustryProfileKey.IT_SERVICES),
        # Decision 3: consulting and marketing firms are not IT/Services.
        ("Professional, Scientific, and Technical Services", IndustryProfileKey.GENERAL),
        ("Retail Trade", IndustryProfileKey.RETAIL),
        ("Unknown", IndustryProfileKey.GENERAL),
        (None, IndustryProfileKey.GENERAL),
    ],
)
def test_industry_maps_to_a_profile_or_general(
    industry: str | None, expected: IndustryProfileKey
) -> None:
    """Six NAICS sectors have a profile; everything else, Unknown and None use General."""
    assert pick_industry_key(industry) is expected


def test_each_listed_industry_has_exactly_one_sector() -> None:
    """The mapping covers the six named industries once each (General is only the fallback)."""
    assert sorted(INDUSTRY_PROFILE_BY_SECTOR.values()) == sorted(
        key for key in IndustryProfileKey if key is not IndustryProfileKey.GENERAL
    )


@pytest.mark.parametrize(
    ("employees", "expected"),
    [
        (1, SizeProfileKey.SMB),
        (200, SizeProfileKey.SMB),
        (201, SizeProfileKey.MID_MARKET),
        (1000, SizeProfileKey.MID_MARKET),
        (1001, SizeProfileKey.ENTERPRISE),
        (250_000, SizeProfileKey.ENTERPRISE),
        (0, None),  # below every band
        (None, None),  # unknown size: no size profile (decision 10b)
    ],
)
def test_size_band_edges(
    db_session: Session, employees: int | None, expected: SizeProfileKey | None
) -> None:
    """The band edges 200/201 and 1,000/1,001 pick the right profile; unknown gets none."""
    seed_defaults(db_session)

    assert pick_size_key(db_session, employees) is expected


def test_tone_comes_from_the_most_specific_non_empty_layer(db_session: Session) -> None:
    """Industry tone beats size tone, size beats voice, and an empty layer is skipped."""
    seed_defaults(db_session)
    _size(db_session, SizeProfileKey.SMB).tone = "size tone"
    _industry(db_session, IndustryProfileKey.HEALTHCARE).tone = "industry tone"
    db_session.flush()

    both = resolve_profiles(db_session, "Health Care and Social Assistance", 50)
    hospitality = "Accommodation and Food Services"  # Hospitality has no tone of its own
    size_only = resolve_profiles(db_session, hospitality, 50)
    voice_only = resolve_profiles(db_session, hospitality, None)

    assert both.tone == "industry tone"
    assert size_only.tone == "size tone"
    assert voice_only.tone == "Clear, practical, peer-to-peer."


def test_text_fields_are_combined_industry_first(db_session: Session) -> None:
    """Pain points, offerings, examples and avoid are joined industry then size, none dropped."""
    seed_defaults(db_session)
    industry = _industry(db_session, IndustryProfileKey.MANUFACTURING)
    size = _size(db_session, SizeProfileKey.ENTERPRISE)
    industry.pain_points, size.pain_points = "industry pain", "size pain"
    industry.avoid, size.avoid = "industry avoid", "size avoid"
    industry.offerings = "industry offering"
    size.offerings = ""  # empty layer: only the industry text shows
    # Both layers ship default phrases; clear them so the combined value is empty.
    industry.example_phrases, size.example_phrases = "", ""
    db_session.flush()

    result = resolve_profiles(db_session, "Manufacturing", 5000)

    assert result.pain_points == f"industry pain{LAYER_SEPARATOR}size pain"
    assert result.avoid == f"industry avoid{LAYER_SEPARATOR}size avoid"
    assert result.offerings == "industry offering"
    assert result.example_phrases == ""


def test_banned_words_and_voice_fields_always_come_from_the_voice(db_session: Session) -> None:
    """Banned words are the voice's whatever the profiles say, and the voice text passes through."""
    seed_defaults(db_session)
    voice = db_session.scalars(select(VoiceSetting)).one()
    voice.company_description = "We build Salesforce solutions."
    voice.banned_words = ["guarantee", "act now"]
    db_session.flush()

    result = resolve_profiles(db_session, "Manufacturing", 50)

    assert result.banned_words == ("guarantee", "act now")
    assert result.company_description == "We build Salesforce solutions."
    assert "Salesforce expertise" in result.differentiator
    assert result.voice_tone == "Clear, practical, peer-to-peer."


def test_summary_names_the_profiles_that_applied(db_session: Session) -> None:
    """The result names the size and industry profiles used; unknown size gives no size name."""
    seed_defaults(db_session)

    known = resolve_profiles(db_session, "Information", 300)
    no_size = resolve_profiles(db_session, "Information", None)
    unmapped = resolve_profiles(db_session, "Utilities", 300)

    assert (known.size_profile, known.industry_profile) == ("Mid-market", "IT/Services")
    assert (no_size.size_profile, no_size.industry_profile) == (None, "IT/Services")
    assert unmapped.industry_profile == "General"


def test_unseeded_database_resolves_to_empty_guidance(db_session: Session) -> None:
    """With nothing seeded drafting still works: every layer counts as empty, no error."""
    result = resolve_profiles(db_session, "Manufacturing", 50)

    assert result.tone == ""
    assert result.banned_words == ()
    assert (result.voice_tone, result.size_profile, result.industry_profile) == (None, None, None)
