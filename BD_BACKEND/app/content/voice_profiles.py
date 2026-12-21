"""Voice and size/industry profile service: read, edit, restore default, history (M4-A2).

Needed because the global voice and the segment profiles steer every AI draft (D-085) and only
an admin may change them (D-113: everyone else reads). Rules kept here: an edit changes only the
fields given, a no-op edit writes nothing, every real change saves a ConfigVersion and one audit
event (D-112), and "restore default" resets one item to the built-in values of defaults.py and
saves a new version. The employee ranges and keys of size profiles are fixed; only guidance
text is editable (M4-A2 decision 10). Routes in config_api.py only call these functions, and
every call re-checks the actor's permission.
"""

from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.services import AuditAction
from app.content.config_schemas import (
    ConfigVersionListResponse,
    IndustryProfileListResponse,
    IndustryProfileResponse,
    ProfileGuidanceUpdate,
    SizeProfileListResponse,
    SizeProfileResponse,
    VoiceResponse,
    VoiceUpdate,
)
from app.content.defaults import (
    DEFAULT_INDUSTRY_PROFILES,
    DEFAULT_VOICE,
    EMPTY_GUIDANCE,
    INDUSTRY_DEFAULTS_BY_KEY,
    SIZE_DEFAULTS_BY_KEY,
)
from app.content.models import (
    ConfigType,
    IndustryProfile,
    IndustryProfileKey,
    SizeProfile,
    SizeProfileKey,
    VoiceSetting,
)
from app.content.versions import (
    ConfigNotFoundError,
    list_versions,
    load_version_snapshot,
    record_config_change,
    require_permission,
)
from app.core.models import User
from app.core.permissions import Permission

VOICE_TEXT_FIELDS = ("company_description", "differentiator", "tone")
PROFILE_GUIDANCE_FIELDS = ("pain_points", "offerings", "tone", "avoid", "example_phrases")

Profile = SizeProfile | IndustryProfile


def _apply_changes(row: object, values: Mapping[str, object]) -> list[str]:
    """Set each given value that differs from the row's and return the names that changed.

    A value of None means "not given" and is skipped.
    """
    changed: list[str] = []
    for field, value in values.items():
        if value is not None and getattr(row, field) != value:
            setattr(row, field, value)
            changed.append(field)
    return changed


# --- Voice ---


def voice_snapshot(voice: VoiceSetting) -> dict[str, object]:
    """The voice's values as stored in a ConfigVersion."""
    return {
        "company_description": voice.company_description,
        "differentiator": voice.differentiator,
        "tone": voice.tone,
        "banned_words": list(voice.banned_words),
    }


def _voice_response(voice: VoiceSetting) -> VoiceResponse:
    """Build the API shape of the voice."""
    return VoiceResponse(
        id=voice.id,
        company_description=voice.company_description,
        differentiator=voice.differentiator,
        tone=voice.tone,
        banned_words=list(voice.banned_words),
        updated_by=voice.updated_by,
        created_at=voice.created_at,
        updated_at=voice.updated_at,
    )


def _load_voice(db: Session, *, lock: bool = False) -> VoiceSetting:
    """Load the one voice row, locked for update when it is about to change.

    Raises:
        ConfigNotFoundError: no voice row exists (the defaults were not seeded).
    """
    statement = select(VoiceSetting)
    if lock:
        statement = statement.with_for_update()
    voice = db.scalars(statement).first()
    if voice is None:
        raise ConfigNotFoundError
    return voice


def get_voice(db: Session, actor: User) -> VoiceResponse:
    """Return the global voice (every role may read, D-113).

    Raises:
        PermissionDeniedError: the actor may not view content settings.
        ConfigNotFoundError: the voice was never seeded.
    """
    require_permission(actor, Permission.VIEW_CONTENT_CONFIG)
    return _voice_response(_load_voice(db))


def update_voice(
    db: Session, actor: User, data: VoiceUpdate, *, ip_address: str | None = None
) -> VoiceResponse:
    """Change the voice's text and/or banned words (admin only).

    Banned words are already trimmed and lowercased by the schema; duplicates are dropped here
    keeping the first occurrence. Nothing is written or audited when the request changes nothing.

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        ConfigNotFoundError: the voice was never seeded.
    """
    require_permission(actor, Permission.EDIT_CONTENT_CONFIG)
    voice = _load_voice(db, lock=True)
    values: dict[str, object] = {name: getattr(data, name) for name in VOICE_TEXT_FIELDS}
    if data.banned_words is not None:
        values["banned_words"] = list(dict.fromkeys(data.banned_words))
    changed = _apply_changes(voice, values)
    if not changed:
        return _voice_response(voice)

    voice.updated_by = actor.id
    db.flush()
    record_config_change(
        db,
        action=AuditAction.CONTENT_CONFIG_UPDATED,
        actor=actor,
        config_type=ConfigType.VOICE,
        config_id=voice.id,
        snapshot=voice_snapshot(voice),
        changed_fields=changed,
        ip_address=ip_address,
    )
    db.commit()
    return _voice_response(voice)


def restore_voice_default(
    db: Session, actor: User, *, ip_address: str | None = None
) -> VoiceResponse:
    """Reset the voice to the built-in default, banned words included (admin only, D-112).

    Saves a version and an audit row only when the restore changes something: a voice that
    already equals the default is returned as it is (an unchanged copy is not a version).

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        ConfigNotFoundError: the voice was never seeded.
    """
    require_permission(actor, Permission.EDIT_CONTENT_CONFIG)
    voice = _load_voice(db, lock=True)
    before = voice_snapshot(voice)
    voice.company_description = DEFAULT_VOICE.company_description
    voice.differentiator = DEFAULT_VOICE.differentiator
    voice.tone = DEFAULT_VOICE.tone
    voice.banned_words = list(DEFAULT_VOICE.banned_words)
    if voice_snapshot(voice) == before:
        return _voice_response(voice)
    voice.updated_by = actor.id
    db.flush()
    record_config_change(
        db,
        action=AuditAction.CONTENT_CONFIG_RESTORED,
        actor=actor,
        config_type=ConfigType.VOICE,
        config_id=voice.id,
        snapshot=voice_snapshot(voice),
        ip_address=ip_address,
    )
    db.commit()
    return _voice_response(voice)


def restore_voice_version(
    db: Session, actor: User, version_number: int, *, ip_address: str | None = None
) -> VoiceResponse:
    """Set the voice back to the values of an earlier version (admin only, D-112).

    The restore is saved as a new version (history is never rewritten) and audited as a restore.
    Nothing is saved when the voice already equals that version.

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        ConfigNotFoundError: the voice was never seeded or has no such version.
    """
    require_permission(actor, Permission.EDIT_CONTENT_CONFIG)
    voice = _load_voice(db, lock=True)
    snapshot = load_version_snapshot(db, ConfigType.VOICE, voice.id, version_number)
    values: dict[str, object] = {name: snapshot.get(name) for name in VOICE_TEXT_FIELDS}
    banned = snapshot.get("banned_words")
    values["banned_words"] = list(banned) if isinstance(banned, list) else None
    if not _apply_changes(voice, values):
        return _voice_response(voice)
    voice.updated_by = actor.id
    db.flush()
    record_config_change(
        db,
        action=AuditAction.CONTENT_CONFIG_RESTORED,
        actor=actor,
        config_type=ConfigType.VOICE,
        config_id=voice.id,
        snapshot=voice_snapshot(voice),
        ip_address=ip_address,
    )
    db.commit()
    return _voice_response(voice)


def voice_versions(db: Session, actor: User) -> ConfigVersionListResponse:
    """The voice's version history, newest first.

    Raises:
        PermissionDeniedError: the actor may not view content settings.
        ConfigNotFoundError: the voice was never seeded.
    """
    require_permission(actor, Permission.VIEW_CONTENT_CONFIG)
    voice = _load_voice(db)
    return list_versions(db, actor, ConfigType.VOICE, voice.id, voice_snapshot(voice))


# --- Profiles (size and industry share their guidance fields) ---


def profile_snapshot(profile: Profile) -> dict[str, object]:
    """A profile's values as stored in a ConfigVersion (size profiles include their range)."""
    snapshot: dict[str, object] = {"key": profile.key.value, "name": profile.name}
    if isinstance(profile, SizeProfile):
        snapshot["min_employees"] = profile.min_employees
        snapshot["max_employees"] = profile.max_employees
    for field in PROFILE_GUIDANCE_FIELDS:
        snapshot[field] = getattr(profile, field)
    return snapshot


def _size_response(profile: SizeProfile) -> SizeProfileResponse:
    """Build the API shape of a size profile."""
    return SizeProfileResponse.model_validate(profile, from_attributes=True)


def _industry_response(profile: IndustryProfile) -> IndustryProfileResponse:
    """Build the API shape of an industry profile."""
    return IndustryProfileResponse.model_validate(profile, from_attributes=True)


def _load_profile[Row: (SizeProfile, IndustryProfile)](
    db: Session, model: type[Row], key: SizeProfileKey | IndustryProfileKey, *, lock: bool = False
) -> Row:
    """Load one profile by key, locked for update when it is about to change.

    Raises:
        ConfigNotFoundError: no such profile exists (the defaults were not seeded).
    """
    statement = select(model).where(model.key == key)
    if lock:
        statement = statement.with_for_update()
    profile = db.scalars(statement).first()
    if profile is None:
        raise ConfigNotFoundError
    return profile


def _update_profile[Row: (SizeProfile, IndustryProfile)](
    db: Session,
    actor: User,
    model: type[Row],
    config_type: ConfigType,
    key: SizeProfileKey | IndustryProfileKey,
    data: ProfileGuidanceUpdate,
    ip_address: str | None,
) -> Row:
    """Apply a guidance edit to one profile and record it; returns the (committed) row."""
    require_permission(actor, Permission.EDIT_CONTENT_CONFIG)
    profile = _load_profile(db, model, key, lock=True)
    changed = _apply_changes(
        profile, {name: getattr(data, name) for name in PROFILE_GUIDANCE_FIELDS}
    )
    if not changed:
        return profile
    db.flush()
    record_config_change(
        db,
        action=AuditAction.CONTENT_CONFIG_UPDATED,
        actor=actor,
        config_type=config_type,
        config_id=profile.id,
        snapshot=profile_snapshot(profile),
        changed_fields=changed,
        ip_address=ip_address,
    )
    db.commit()
    return profile


def _restore_profile[Row: (SizeProfile, IndustryProfile)](
    db: Session,
    actor: User,
    model: type[Row],
    config_type: ConfigType,
    key: SizeProfileKey | IndustryProfileKey,
    default_name: str,
    ip_address: str | None,
    default_texts: Mapping[str, str] | None = None,
) -> Row:
    """Reset one profile's name and guidance to the defaults and record it.

    `default_texts` holds the built-in guidance by field name (industries with approved wording);
    a field it does not name resets to empty.

    Nothing is saved or audited when the profile already equals the default (no empty version).
    """
    require_permission(actor, Permission.EDIT_CONTENT_CONFIG)
    profile = _load_profile(db, model, key, lock=True)
    before = profile_snapshot(profile)
    profile.name = default_name
    for field in PROFILE_GUIDANCE_FIELDS:
        setattr(profile, field, (default_texts or {}).get(field, EMPTY_GUIDANCE))
    if profile_snapshot(profile) == before:
        return profile
    db.flush()
    record_config_change(
        db,
        action=AuditAction.CONTENT_CONFIG_RESTORED,
        actor=actor,
        config_type=config_type,
        config_id=profile.id,
        snapshot=profile_snapshot(profile),
        ip_address=ip_address,
    )
    db.commit()
    return profile


def _restore_profile_version[Row: (SizeProfile, IndustryProfile)](
    db: Session,
    actor: User,
    model: type[Row],
    config_type: ConfigType,
    key: SizeProfileKey | IndustryProfileKey,
    version_number: int,
    ip_address: str | None,
) -> Row:
    """Set one profile's guidance back to an earlier version and record it as a restore.

    The name and employee range are fixed, so only the guidance texts come from the snapshot.
    Nothing is saved when the profile already equals that version.
    """
    require_permission(actor, Permission.EDIT_CONTENT_CONFIG)
    profile = _load_profile(db, model, key, lock=True)
    snapshot = load_version_snapshot(db, config_type, profile.id, version_number)
    changed = _apply_changes(
        profile, {name: snapshot.get(name) for name in PROFILE_GUIDANCE_FIELDS}
    )
    if not changed:
        return profile
    db.flush()
    record_config_change(
        db,
        action=AuditAction.CONTENT_CONFIG_RESTORED,
        actor=actor,
        config_type=config_type,
        config_id=profile.id,
        snapshot=profile_snapshot(profile),
        ip_address=ip_address,
    )
    db.commit()
    return profile


# --- Size profiles ---


def list_size_profiles(db: Session, actor: User) -> SizeProfileListResponse:
    """Every size profile, smallest band first (every role may read, D-113).

    Raises:
        PermissionDeniedError: the actor may not view content settings.
    """
    require_permission(actor, Permission.VIEW_CONTENT_CONFIG)
    rows = db.scalars(select(SizeProfile).order_by(SizeProfile.min_employees)).all()
    return SizeProfileListResponse(profiles=[_size_response(row) for row in rows])


def update_size_profile(
    db: Session,
    actor: User,
    key: SizeProfileKey,
    data: ProfileGuidanceUpdate,
    *,
    ip_address: str | None = None,
) -> SizeProfileResponse:
    """Change one size profile's guidance text (admin only).

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        ConfigNotFoundError: the profile was never seeded.
    """
    profile = _update_profile(
        db, actor, SizeProfile, ConfigType.SIZE_PROFILE, key, data, ip_address
    )
    return _size_response(profile)


def restore_size_profile_default(
    db: Session, actor: User, key: SizeProfileKey, *, ip_address: str | None = None
) -> SizeProfileResponse:
    """Reset one size profile to its built-in default guidance text (admin only).

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        ConfigNotFoundError: the profile was never seeded.
    """
    profile = _restore_profile(
        db,
        actor,
        SizeProfile,
        ConfigType.SIZE_PROFILE,
        key,
        SIZE_DEFAULTS_BY_KEY[key].name,
        ip_address,
        default_texts={
            field: getattr(SIZE_DEFAULTS_BY_KEY[key], field) for field in PROFILE_GUIDANCE_FIELDS
        },
    )
    return _size_response(profile)


def restore_size_profile_version(
    db: Session,
    actor: User,
    key: SizeProfileKey,
    version_number: int,
    *,
    ip_address: str | None = None,
) -> SizeProfileResponse:
    """Set one size profile back to an earlier version (admin only, D-112).

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        ConfigNotFoundError: the profile was never seeded or has no such version.
    """
    profile = _restore_profile_version(
        db, actor, SizeProfile, ConfigType.SIZE_PROFILE, key, version_number, ip_address
    )
    return _size_response(profile)


def size_profile_versions(
    db: Session, actor: User, key: SizeProfileKey
) -> ConfigVersionListResponse:
    """One size profile's version history, newest first.

    Raises:
        PermissionDeniedError: the actor may not view content settings.
        ConfigNotFoundError: the profile was never seeded.
    """
    require_permission(actor, Permission.VIEW_CONTENT_CONFIG)
    profile = _load_profile(db, SizeProfile, key)
    return list_versions(db, actor, ConfigType.SIZE_PROFILE, profile.id, profile_snapshot(profile))


# --- Industry profiles ---


def list_industry_profiles(db: Session, actor: User) -> IndustryProfileListResponse:
    """Every industry profile in the agreed order, General last (every role may read, D-113).

    Raises:
        PermissionDeniedError: the actor may not view content settings.
    """
    require_permission(actor, Permission.VIEW_CONTENT_CONFIG)
    order = {profile.key: index for index, profile in enumerate(DEFAULT_INDUSTRY_PROFILES)}
    rows = sorted(db.scalars(select(IndustryProfile)).all(), key=lambda row: order[row.key])
    return IndustryProfileListResponse(profiles=[_industry_response(row) for row in rows])


def update_industry_profile(
    db: Session,
    actor: User,
    key: IndustryProfileKey,
    data: ProfileGuidanceUpdate,
    *,
    ip_address: str | None = None,
) -> IndustryProfileResponse:
    """Change one industry profile's guidance text (admin only).

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        ConfigNotFoundError: the profile was never seeded.
    """
    profile = _update_profile(
        db, actor, IndustryProfile, ConfigType.INDUSTRY_PROFILE, key, data, ip_address
    )
    return _industry_response(profile)


def restore_industry_profile_default(
    db: Session, actor: User, key: IndustryProfileKey, *, ip_address: str | None = None
) -> IndustryProfileResponse:
    """Reset one industry profile to its built-in default guidance text (admin only).

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        ConfigNotFoundError: the profile was never seeded.
    """
    profile = _restore_profile(
        db,
        actor,
        IndustryProfile,
        ConfigType.INDUSTRY_PROFILE,
        key,
        INDUSTRY_DEFAULTS_BY_KEY[key].name,
        ip_address,
        default_texts={
            field: getattr(INDUSTRY_DEFAULTS_BY_KEY[key], field)
            for field in PROFILE_GUIDANCE_FIELDS
        },
    )
    return _industry_response(profile)


def restore_industry_profile_version(
    db: Session,
    actor: User,
    key: IndustryProfileKey,
    version_number: int,
    *,
    ip_address: str | None = None,
) -> IndustryProfileResponse:
    """Set one industry profile back to an earlier version (admin only, D-112).

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        ConfigNotFoundError: the profile was never seeded or has no such version.
    """
    profile = _restore_profile_version(
        db, actor, IndustryProfile, ConfigType.INDUSTRY_PROFILE, key, version_number, ip_address
    )
    return _industry_response(profile)


def industry_profile_versions(
    db: Session, actor: User, key: IndustryProfileKey
) -> ConfigVersionListResponse:
    """One industry profile's version history, newest first.

    Raises:
        PermissionDeniedError: the actor may not view content settings.
        ConfigNotFoundError: the profile was never seeded.
    """
    require_permission(actor, Permission.VIEW_CONTENT_CONFIG)
    profile = _load_profile(db, IndustryProfile, key)
    return list_versions(
        db, actor, ConfigType.INDUSTRY_PROFILE, profile.id, profile_snapshot(profile)
    )
