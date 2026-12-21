"""Idempotent seed for the default voice, profiles and email structures (M4-A2).

Needed because migration 0009 creates the content tables empty, yet the editing screens, "restore
default" and the drafting engine all expect the voice, the three size profiles, the six industry
profiles and the three structures to exist. Running it twice is safe: anything that already exists
is skipped, so admin edits are never overwritten (use "restore default" for that). The voice and
each structure get version 1 of their history; size and industry profiles with default wording get
version 1 too, while an empty one gets none until an admin makes the first real edit.
Run it once per environment with
`python -m app.content.seed_defaults` from BD_BACKEND (in Docker:
`docker compose exec api python -m app.content.seed_defaults`), like seed_reference_data.
"""

import sys
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.content.defaults import (
    DEFAULT_INDUSTRY_PROFILES,
    DEFAULT_SIZE_PROFILES,
    DEFAULT_STRUCTURES,
    DEFAULT_VOICE,
)
from app.content.models import (
    ConfigType,
    EmailStructure,
    IndustryProfile,
    SizeProfile,
    StructureSection,
    VoiceSetting,
)
from app.content.structures import structure_snapshot
from app.content.versions import snapshot_config
from app.content.voice_profiles import PROFILE_GUIDANCE_FIELDS, profile_snapshot, voice_snapshot
from app.db import get_engine


@dataclass(frozen=True, slots=True)
class SeedResult:
    """How many items one seed run added (all zero on a repeat run)."""

    voice_added: int
    size_profiles_added: int
    industry_profiles_added: int
    structures_added: int


def _seed_voice(session: Session) -> int:
    """Create the voice with its defaults unless one exists; returns 1 if created."""
    if session.scalars(select(VoiceSetting)).first() is not None:
        return 0
    voice = VoiceSetting(
        company_description=DEFAULT_VOICE.company_description,
        differentiator=DEFAULT_VOICE.differentiator,
        tone=DEFAULT_VOICE.tone,
        banned_words=list(DEFAULT_VOICE.banned_words),
    )
    session.add(voice)
    session.flush()
    snapshot_config(session, ConfigType.VOICE, voice.id, voice_snapshot(voice), None)
    return 1


def _seed_size_profiles(session: Session) -> int:
    """Create the size profiles that are missing; returns how many were created."""
    existing = set(session.scalars(select(SizeProfile.key)))
    added = 0
    for default in DEFAULT_SIZE_PROFILES:
        if default.key in existing:
            continue
        profile = SizeProfile(
            key=default.key,
            name=default.name,
            min_employees=default.min_employees,
            max_employees=default.max_employees,
            pain_points=default.pain_points,
            offerings=default.offerings,
            tone=default.tone,
            avoid=default.avoid,
            example_phrases=default.example_phrases,
        )
        session.add(profile)
        session.flush()
        # Only a profile that carries default wording gets version 1; a blank copy is not
        # history, so an empty one waits for its first real edit.
        if any(getattr(default, field) for field in PROFILE_GUIDANCE_FIELDS):
            snapshot_config(
                session, ConfigType.SIZE_PROFILE, profile.id, profile_snapshot(profile), None
            )
        added += 1
    return added


def _seed_industry_profiles(session: Session) -> int:
    """Create the industry profiles that are missing; returns how many were created."""
    existing = set(session.scalars(select(IndustryProfile.key)))
    added = 0
    for default in DEFAULT_INDUSTRY_PROFILES:
        if default.key in existing:
            continue
        profile = IndustryProfile(
            key=default.key,
            name=default.name,
            pain_points=default.pain_points,
            offerings=default.offerings,
            tone=default.tone,
            avoid=default.avoid,
            example_phrases=default.example_phrases,
        )
        session.add(profile)
        session.flush()
        # Only a profile that carries default wording gets version 1; an empty one has none,
        # as for the size profiles above.
        if any(getattr(default, field) for field in PROFILE_GUIDANCE_FIELDS):
            snapshot_config(
                session, ConfigType.INDUSTRY_PROFILE, profile.id, profile_snapshot(profile), None
            )
        added += 1
    return added


def _seed_structures(session: Session) -> int:
    """Create the structures (with their sections) that are missing; returns how many."""
    existing = set(session.scalars(select(EmailStructure.step)))
    added = 0
    for default in DEFAULT_STRUCTURES:
        if default.step in existing:
            continue
        structure = EmailStructure(
            step=default.step,
            name=default.name,
            min_words=default.min_words,
            max_words=default.max_words,
        )
        session.add(structure)
        session.flush()
        sections = [
            StructureSection(
                structure_id=structure.id,
                position=section.position,
                kind=section.kind,
                name=section.name,
                content=section.content,
                max_chars=section.max_chars,
                is_optional=section.is_optional,
            )
            for section in default.sections
        ]
        session.add_all(sections)
        session.flush()
        snapshot_config(
            session,
            ConfigType.EMAIL_STRUCTURE,
            structure.id,
            structure_snapshot(structure, sections),
            None,
        )
        added += 1
    return added


def seed_defaults(session: Session) -> SeedResult:
    """Add the default content that is missing; never commits.

    The caller owns the transaction, so a failed run leaves nothing half-seeded.
    """
    return SeedResult(
        voice_added=_seed_voice(session),
        size_profiles_added=_seed_size_profiles(session),
        industry_profiles_added=_seed_industry_profiles(session),
        structures_added=_seed_structures(session),
    )


def main() -> int:
    """Seed the configured database and print how many items were added."""
    with Session(get_engine()) as session:
        result = seed_defaults(session)
        session.commit()
    print(
        f"Added {result.voice_added} voice, {result.size_profiles_added} size profiles, "
        f"{result.industry_profiles_added} industry profiles and "
        f"{result.structures_added} structures."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
