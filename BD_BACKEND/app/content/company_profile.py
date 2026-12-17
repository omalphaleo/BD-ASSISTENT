"""Company details for the email signature: typed read and admin write (T-523).

Needed because every outgoing email signs off with the company's logo, website, LinkedIn page,
location, tagline and the reps' default job title, and an admin must be able to change them
without a deploy. The six values are rows of the existing `settings` table (keys `company.*`), so
no table is added. A missing row means the code default below (nothing is seeded by a migration;
the first admin save writes all six rows), and a stored value that fails validation is ignored
in favour of the default, so a bad edit can never put an unsafe link into an email. Every real
change saves a ConfigVersion and one `content_config.updated` audit event listing the changed
field names (never the values). read_company_profile() is the no-permission entry point for
drafting and sending; get/update re-check the actor's permission.
"""

import uuid
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, fields
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.services import AuditAction
from app.content import company_rules as rules
from app.content.models import ConfigType, ConfigVersion
from app.content.versions import (
    ConfigValidationError,
    record_config_change,
    require_permission,
    snapshot_config,
)
from app.core.models import Setting, User
from app.core.permissions import Permission

# The company details are one configuration with one history; config_versions needs an id for
# it, and this fixed value is it (there is no row in a content table to point at).
COMPANY_PROFILE_ID: Final = uuid.UUID("6c1a4f0e-8d27-4b59-a1f3-2e7b9c5d0a41")


@dataclass(frozen=True, slots=True)
class CompanyProfile:
    """The company details a signature uses. Every value may be empty (the line is then left out).

    Attributes:
        website: https address of the company site.
        linkedin_url: https address of the company page on linkedin.com.
        location: Plain text such as "Hyderabad, Telangana".
        tagline: One plain-text sentence, shown in quotes under the signature.
        logo_url: https address of the logo image, used only by the HTML signature.
        default_title: The job title every rep signs with (reps have no profile of their own).
    """

    website: str
    linkedin_url: str
    location: str
    tagline: str
    logo_url: str
    default_title: str


@dataclass(frozen=True, slots=True)
class CompanyProfileState:
    """The details plus the history version they were saved at (0 = never saved, code defaults)."""

    profile: CompanyProfile
    version: int


# The values used until an admin saves (the website, LinkedIn page, logo and location are from
# the approved request; the tagline and the title start empty on purpose).
DEFAULT_COMPANY_PROFILE: Final = CompanyProfile(
    website="https://alphaleo.tech/",
    linkedin_url="https://www.linkedin.com/company/alphaleo/home/",
    location="Hyderabad, Telangana",
    tagline="",
    logo_url="https://alphaleo.tech/wp-content/uploads/2025/11/alphaleo-logo-transparent.png",
    default_title="",
)

FIELD_NAMES: Final = tuple(field.name for field in fields(CompanyProfile))
# Field name -> settings key.
SETTING_KEYS: Final[dict[str, str]] = {
    "website": "company.website",
    "linkedin_url": "company.linkedin_url",
    "location": "company.location",
    "tagline": "company.tagline",
    "logo_url": "company.logo_url",
    "default_title": "company.default_title",
}
# Field name -> the rule that cleans and checks its value.
_VALIDATORS: Final[dict[str, Callable[[str], str]]] = {
    "website": rules.validate_https_url,
    "linkedin_url": rules.validate_linkedin_url,
    "location": lambda raw: rules.validate_plain_text(raw, rules.MAX_LOCATION_LENGTH),
    "tagline": lambda raw: rules.validate_plain_text(raw, rules.MAX_TAGLINE_LENGTH),
    "logo_url": rules.validate_logo_url,
    "default_title": lambda raw: rules.validate_plain_text(raw, rules.MAX_TITLE_LENGTH),
}
# Fixed 422 texts per field; none repeats the input.
_FIELD_LABELS: Final[dict[str, str]] = {
    "website": "The website",
    "linkedin_url": "The LinkedIn address",
    "location": "The location",
    "tagline": "The tagline",
    "logo_url": "The logo address",
    "default_title": "The default title",
}


class CompanyProfileConflictError(Exception):
    """The details changed since the admin loaded them; nothing was saved (HTTP 409)."""


def _validated_value(field: str, raw: object) -> str | None:
    """The cleaned value, or None when it is not a string or breaks the field's rule."""
    if not isinstance(raw, str):
        return None
    try:
        return _VALIDATORS[field](raw)
    except rules.InvalidCompanyValueError:
        return None


def _profile_from_rows(rows: Mapping[str, Setting]) -> CompanyProfile:
    """Build the profile from stored rows; a missing or unusable value takes the code default."""
    values: dict[str, str] = {}
    for field in FIELD_NAMES:
        row = rows.get(SETTING_KEYS[field])
        stored = _validated_value(field, row.value) if row is not None else None
        values[field] = getattr(DEFAULT_COMPANY_PROFILE, field) if stored is None else stored
    return CompanyProfile(**values)


def _rows(db: Session, *, lock: bool = False) -> dict[str, Setting]:
    """The company settings rows that exist, locked for update when about to change."""
    statement = select(Setting).where(Setting.key.in_(list(SETTING_KEYS.values())))
    if lock:
        statement = statement.with_for_update()
    return {row.key: row for row in db.scalars(statement)}


def _latest_version(db: Session) -> int:
    """The newest history version number (0 when the details were never saved)."""
    return (
        db.scalar(
            select(func.max(ConfigVersion.version_number)).where(
                ConfigVersion.config_type == ConfigType.COMPANY_PROFILE,
                ConfigVersion.config_id == COMPANY_PROFILE_ID,
            )
        )
        or 0
    )


def read_company_profile(db: Session) -> CompanyProfile:
    """The effective company details (defaults where nothing was saved).

    No permission check: this is the entry point for drafting and for building the email to
    send. Every value was validated when stored and is validated again here.
    """
    return _profile_from_rows(_rows(db))


def get_company_profile(db: Session, actor: User) -> CompanyProfileState:
    """The details and their version for the admin screen (every role may read, like D-113).

    Raises:
        PermissionDeniedError: the actor may not view content settings.
    """
    require_permission(actor, Permission.VIEW_CONTENT_CONFIG)
    return CompanyProfileState(profile=read_company_profile(db), version=_latest_version(db))


def _clean_all(values: Mapping[str, str]) -> dict[str, str]:
    """Validate a complete set of submitted values.

    Raises:
        ConfigValidationError: a value breaks its rule (the message names the field only).
    """
    cleaned: dict[str, str] = {}
    for field in FIELD_NAMES:
        try:
            cleaned[field] = _VALIDATORS[field](values[field])
        except rules.InvalidCompanyValueError as error:
            raise ConfigValidationError(f"{_FIELD_LABELS[field]} {error}.") from error
    return cleaned


def _write_row(db: Session, key: str, value: str, actor: User, existing: Setting | None) -> None:
    """Create or update one settings row, bumping the row's own version on an update."""
    if existing is not None:
        existing.value = value
        existing.version += 1
        existing.updated_by = actor.id
    else:
        db.add(Setting(key=key, value=value, version=1, updated_by=actor.id))


def update_company_profile(
    db: Session,
    actor: User,
    values: Mapping[str, str],
    expected_version: int,
    *,
    ip_address: str | None = None,
) -> CompanyProfileState:
    """Save a complete set of company details (admin only).

    Everything is validated before anything is written. A save that changes nothing writes and
    audits nothing. The first save also writes the unchanged fields (so later changes to the code
    defaults cannot alter them) and first records the pre-change values as history version 1, so
    "what it was before" is never lost.

    Args:
        values: All six fields (see FIELD_NAMES).
        expected_version: The version the admin saw when loading the screen (0 if never saved).

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        ConfigValidationError: a value breaks its rule.
        CompanyProfileConflictError: someone else saved the details since they were loaded.
    """
    require_permission(actor, Permission.EDIT_CONTENT_CONFIG)
    cleaned = _clean_all(values)
    rows = _rows(db, lock=True)
    current = _profile_from_rows(rows)
    current_version = _latest_version(db)
    if expected_version != current_version:
        raise CompanyProfileConflictError
    changed = [field for field in FIELD_NAMES if cleaned[field] != getattr(current, field)]
    if not changed:
        return CompanyProfileState(profile=current, version=current_version)

    try:
        if current_version == 0:
            # Nothing was ever saved: keep the values being replaced as version 1.
            snapshot_config(
                db, ConfigType.COMPANY_PROFILE, COMPANY_PROFILE_ID, asdict(current), None
            )
        for field in FIELD_NAMES:
            key = SETTING_KEYS[field]
            if field in changed or key not in rows:
                _write_row(db, key, cleaned[field], actor, rows.get(key))
        db.flush()
        record_config_change(
            db,
            action=AuditAction.CONTENT_CONFIG_UPDATED,
            actor=actor,
            config_type=ConfigType.COMPANY_PROFILE,
            config_id=COMPANY_PROFILE_ID,
            snapshot=cleaned,
            changed_fields=changed,
            ip_address=ip_address,
        )
        db.commit()
    except IntegrityError as error:
        # Two admins saved for the first time together: the unique key or version number lost.
        db.rollback()
        raise CompanyProfileConflictError from error
    return CompanyProfileState(profile=CompanyProfile(**cleaned), version=_latest_version(db))
