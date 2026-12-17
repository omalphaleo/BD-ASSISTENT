"""Request and response shapes of the voice, profile and structure endpoints (M4-A2).

Needed so the /content endpoints, the generated frontend client (M4-A5) and the services agree on
one contract before any logic exists. Pydantic v2 models only; the one rule kept here is input
shape: trimmed text, named length limits and "at least one field to change". Rules that need the
database or the defaults (unknown section, footer guard, word-limit order) live in the services.
"""

import uuid
from datetime import datetime
from typing import Annotated, Any, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.content.models import (
    EmailStructureStep,
    IndustryProfileKey,
    SectionKind,
    SizeProfileKey,
)

# Named limits (CLAUDE.md rule 8). A guidance field is a short brief, not a document: the limit
# keeps the AI payload small and stops a pasted file from being stored as guidance.
MAX_GUIDANCE_LENGTH = 2000
MAX_SECTION_CONTENT_LENGTH = 1000
MAX_BANNED_WORDS = 200
MAX_BANNED_WORD_LENGTH = 100
MAX_SECTION_NAME_LENGTH = 100  # matches structure_sections.name
MAX_SECTIONS_PER_STRUCTURE = 20

# Trimmed text that may be empty: an empty profile field is allowed (the defaults are empty).
GuidanceText = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=MAX_GUIDANCE_LENGTH)
]
# Trimmed and lowercased so "Guarantee" and "guarantee" are one entry; a blank entry is rejected.
BannedWord = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, min_length=1, max_length=MAX_BANNED_WORD_LENGTH
    ),
]
# A section's text must not be blank: a fixed section would send an empty gap, an AI section an
# empty instruction.
SectionContent = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_SECTION_CONTENT_LENGTH),
]
SectionName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_SECTION_NAME_LENGTH)
]


class _AtLeastOneField(BaseModel):
    """Base for update bodies: rejects a request that changes nothing."""

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def _require_a_change(self) -> Self:
        """Reject an empty update.

        Raises:
            ValueError: no field was given.
        """
        if all(getattr(self, name) is None for name in type(self).model_fields):
            raise ValueError("give at least one field to change")
        return self


# --- Voice ---


class VoiceUpdate(_AtLeastOneField):
    """Changes to the one global voice; only the fields given are changed (D-085)."""

    company_description: GuidanceText | None = None
    differentiator: GuidanceText | None = None
    tone: GuidanceText | None = None
    # The whole list is replaced when given (so an admin can also remove a word).
    banned_words: Annotated[list[BannedWord], Field(max_length=MAX_BANNED_WORDS)] | None = None


class VoiceResponse(BaseModel):
    """The global voice as the screens show it."""

    id: uuid.UUID
    company_description: str
    differentiator: str
    tone: str
    banned_words: list[str]
    updated_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


# --- Size and industry profiles ---


class ProfileGuidanceUpdate(_AtLeastOneField):
    """Changes to one profile's guidance text; the employee range and key are fixed (D-085)."""

    pain_points: GuidanceText | None = None
    offerings: GuidanceText | None = None
    tone: GuidanceText | None = None
    avoid: GuidanceText | None = None
    example_phrases: GuidanceText | None = None


class ProfileGuidanceResponse(BaseModel):
    """The guidance text every profile carries."""

    id: uuid.UUID
    name: str
    pain_points: str
    offerings: str
    tone: str
    avoid: str
    example_phrases: str
    created_at: datetime
    updated_at: datetime


class SizeProfileResponse(ProfileGuidanceResponse):
    """One company-size band; max_employees is None for "and above"."""

    key: SizeProfileKey
    min_employees: int
    max_employees: int | None


class SizeProfileListResponse(BaseModel):
    """Every size profile, smallest band first."""

    profiles: list[SizeProfileResponse]


class IndustryProfileResponse(ProfileGuidanceResponse):
    """One industry profile, or the General fallback."""

    key: IndustryProfileKey


class IndustryProfileListResponse(BaseModel):
    """Every industry profile in the agreed order (General last)."""

    profiles: list[IndustryProfileResponse]


# --- Email structures ---


class SectionUpdate(BaseModel):
    """A change to one existing section, found by its name (a section cannot be renamed).

    A fixed section accepts only new text. An AI section also accepts a character limit and the
    optional flag. Sections are never added, removed, reordered or switched between fixed and
    AI (M4-A2 decision 9).
    """

    model_config = ConfigDict(extra="forbid")

    name: SectionName
    content: SectionContent | None = None
    max_chars: Annotated[int, Field(gt=0)] | None = None
    is_optional: bool | None = None

    @model_validator(mode="after")
    def _require_a_change(self) -> Self:
        """Reject a section entry that changes nothing.

        Raises:
            ValueError: no field besides the name was given.
        """
        if self.content is None and self.max_chars is None and self.is_optional is None:
            raise ValueError("give at least one section field to change")
        return self


SectionUpdateList = Annotated[list[SectionUpdate], Field(max_length=MAX_SECTIONS_PER_STRUCTURE)]


class StructureUpdate(_AtLeastOneField):
    """Changes to one email structure: its word limits and/or some of its sections."""

    min_words: Annotated[int, Field(gt=0)] | None = None
    max_words: Annotated[int, Field(gt=0)] | None = None
    sections: SectionUpdateList | None = None


class SectionResponse(BaseModel):
    """One section of a structure."""

    name: str
    position: int
    kind: SectionKind
    content: str
    max_chars: int | None
    is_optional: bool


class StructureResponse(BaseModel):
    """One email structure with its ordered sections."""

    id: uuid.UUID
    step: EmailStructureStep
    name: str
    min_words: int | None
    max_words: int
    sections: list[SectionResponse]
    created_at: datetime
    updated_at: datetime


class StructureListResponse(BaseModel):
    """The three structures in sequence order."""

    structures: list[StructureResponse]


# --- Company details (the email signature, T-523) ---

# A generous payload cap; the exact per-field limits and the https/linkedin/image rules are
# checked by app.content.company_rules so one rule set serves the API, the service and the email.
MAX_COMPANY_FIELD_PAYLOAD = 1000


class CompanyProfileUpdate(BaseModel):
    """A complete set of company details plus the version the admin saw (PUT, admin only).

    An empty string clears a value (its signature line or the logo is then left out).
    """

    model_config = ConfigDict(extra="forbid")

    website: Annotated[str, Field(max_length=MAX_COMPANY_FIELD_PAYLOAD)]
    linkedin_url: Annotated[str, Field(max_length=MAX_COMPANY_FIELD_PAYLOAD)]
    location: Annotated[str, Field(max_length=MAX_COMPANY_FIELD_PAYLOAD)]
    tagline: Annotated[str, Field(max_length=MAX_COMPANY_FIELD_PAYLOAD)]
    logo_url: Annotated[str, Field(max_length=MAX_COMPANY_FIELD_PAYLOAD)]
    default_title: Annotated[str, Field(max_length=MAX_COMPANY_FIELD_PAYLOAD)]
    # 0 when the details were never saved; a stale number answers 409.
    version: Annotated[int, Field(ge=0)]


class CompanyProfileResponse(BaseModel):
    """The company details as the Email structures screen shows them."""

    website: str
    linkedin_url: str
    location: str
    tagline: str
    logo_url: str
    default_title: str
    version: int


# --- Version history ---


class ConfigVersionResponse(BaseModel):
    """One saved snapshot of a voice, profile or structure (D-112)."""

    version_number: int
    created_by: uuid.UUID | None
    created_at: datetime
    # The full values at that version; readable by every role like the settings themselves.
    snapshot: dict[str, Any]


class ConfigVersionListResponse(BaseModel):
    """The version history of one setting, newest first."""

    versions: list[ConfigVersionResponse]
    total: int
    # The newest version whose values equal the live ones; None when the live values are not in
    # the history (for example a profile that was never edited).
    current_version: int | None = None
