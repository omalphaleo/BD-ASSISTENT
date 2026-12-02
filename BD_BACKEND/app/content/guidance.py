"""Combine voice, size and industry guidance for one lead (M4-A2, D-085).

Needed because each draft is written from the global voice plus the lead's size and industry
profiles (Q-CONTENT-08), and those layers can disagree. The merge rules are the approved ones
(M4-A2 decision 1): `tone` comes from the most specific non-empty layer (industry, then size,
then voice); pain points, offerings, example phrases and things to avoid are combined, industry
first, so a more specific layer never drops another layer's safety wording; banned words always
come from the voice. The AI drafting engine (M4-A4) calls resolve_profiles() and maps the result
to the contract's GuidanceSummary; this module returns its own dataclass because `content` may
not import `ai`.
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.content.models import (
    IndustryProfile,
    IndustryProfileKey,
    SizeProfile,
    SizeProfileKey,
    VoiceSetting,
)

# A lead's standardized industry is a NAICS sector name (D-076). Only these six sectors have
# their own profile; every other sector, a missing industry and "Unknown" use General (M4-A2
# decision 3). IT/Services is "Information" only; consulting and marketing firms (sector
# "Professional, Scientific, and Technical Services") get General. The names are copied from
# the NAICS list in leads/reference_data.py (content does not import leads); a test checks them.
INDUSTRY_PROFILE_BY_SECTOR: dict[str, IndustryProfileKey] = {
    "Manufacturing": IndustryProfileKey.MANUFACTURING,
    "Real Estate and Rental and Leasing": IndustryProfileKey.REAL_ESTATE,
    "Retail Trade": IndustryProfileKey.RETAIL,
    "Accommodation and Food Services": IndustryProfileKey.HOSPITALITY,
    "Health Care and Social Assistance": IndustryProfileKey.HEALTHCARE,
    "Information": IndustryProfileKey.IT_SERVICES,
}

# Separates the combined text of two layers so each stays readable on its own.
LAYER_SEPARATOR = "\n\n"


@dataclass(frozen=True, slots=True)
class ResolvedGuidance:
    """The merged writing guidance for one lead.

    Attributes:
        tone: The most specific non-empty tone (industry, then size, then voice), or "".
        company_description: From the voice.
        differentiator: From the voice.
        pain_points: Industry then size text, combined.
        offerings: Industry then size text, combined.
        example_phrases: Industry then size text, combined.
        avoid: Industry then size text, combined (the voice's banned words are separate).
        banned_words: The voice's banned words; the validators check drafts against them.
        voice_tone: The voice's own tone, shown on the review screen (D-113).
        size_profile: Name of the size profile that applied, or None (no employee count).
        industry_profile: Name of the industry profile that applied (General when none fits).
    """

    tone: str
    company_description: str
    differentiator: str
    pain_points: str
    offerings: str
    example_phrases: str
    avoid: str
    banned_words: tuple[str, ...]
    voice_tone: str | None
    size_profile: str | None
    industry_profile: str | None


def pick_industry_key(industry: str | None) -> IndustryProfileKey:
    """The industry profile for a standardized industry; General for anything else."""
    if industry is None:
        return IndustryProfileKey.GENERAL
    return INDUSTRY_PROFILE_BY_SECTOR.get(industry, IndustryProfileKey.GENERAL)


def pick_size_key(db: Session, employee_count: int | None) -> SizeProfileKey | None:
    """The size profile whose range holds the employee count; None when the count is unknown.

    A missing count gets no size guidance rather than an invented size (M4-A2 decision 10b).
    """
    if employee_count is None:
        return None
    return db.scalars(
        select(SizeProfile.key).where(
            SizeProfile.min_employees <= employee_count,
            (SizeProfile.max_employees.is_(None)) | (SizeProfile.max_employees >= employee_count),
        )
    ).first()


def _combine(*texts: str | None) -> str:
    """Join the non-empty texts, most specific first."""
    return LAYER_SEPARATOR.join(text for text in texts if text)


def resolve_profiles(
    db: Session, industry: str | None, employee_count: int | None
) -> ResolvedGuidance:
    """Merge the voice and the matching size and industry profiles for one lead.

    A layer that is missing (for example the defaults were never seeded) counts as empty, so
    drafting still works, just with less guidance. This is read-only engine code, called by the
    drafting job rather than a user, so it takes no actor.

    Args:
        db: Session of the caller.
        industry: The lead's standardized industry (a NAICS sector name), or None.
        employee_count: The company's employee count, or None.

    Returns:
        The merged guidance and the names of the profiles that applied.
    """
    voice = db.scalars(select(VoiceSetting)).first()
    industry_profile = db.scalars(
        select(IndustryProfile).where(IndustryProfile.key == pick_industry_key(industry))
    ).first()
    size_key = pick_size_key(db, employee_count)
    size_profile = (
        db.scalars(select(SizeProfile).where(SizeProfile.key == size_key)).first()
        if size_key is not None
        else None
    )

    # Most specific first: industry, then size.
    layers = [layer for layer in (industry_profile, size_profile) if layer is not None]
    tones = [layer.tone for layer in layers] + ([voice.tone] if voice is not None else [])
    return ResolvedGuidance(
        tone=next((tone for tone in tones if tone), ""),
        company_description=voice.company_description if voice is not None else "",
        differentiator=voice.differentiator if voice is not None else "",
        pain_points=_combine(*(layer.pain_points for layer in layers)),
        offerings=_combine(*(layer.offerings for layer in layers)),
        example_phrases=_combine(*(layer.example_phrases for layer in layers)),
        avoid=_combine(*(layer.avoid for layer in layers)),
        banned_words=tuple(voice.banned_words) if voice is not None else (),
        voice_tone=voice.tone if voice is not None else None,
        size_profile=size_profile.name if size_profile is not None else None,
        industry_profile=industry_profile.name if industry_profile is not None else None,
    )
