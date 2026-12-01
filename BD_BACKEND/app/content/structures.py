"""Email structure service: read, edit, restore default, history (M4-A2, D-084, D-112).

Needed because the structures decide what the app inserts itself (fixed sections) and what the AI
writes, and reps may edit only the AI parts (D-112), so an admin's edit must not be able to break
that split. Rules kept here (M4-A2 decisions 8 and 9): an admin edits section text, the AI
sections' character limit and optional flag, and the email's word limits only; sections are never
added, removed, reordered or switched between fixed and AI. A fixed section may contain only the
composer's known {tokens} (anything else would reach the prospect as a leftover placeholder), and
the footer must keep the word "unsubscribe" (D-079). Every real change saves a ConfigVersion and
one audit event; a no-op edit writes nothing. Every call re-checks the actor's permission.
"""

from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.services import AuditAction
from app.content.config_schemas import (
    ConfigVersionListResponse,
    SectionResponse,
    SectionUpdate,
    StructureListResponse,
    StructureResponse,
    StructureUpdate,
)
from app.content.defaults import (
    ALLOWED_FIXED_TOKENS,
    FOOTER_REQUIRED_WORD,
    FOOTER_SECTION_NAME,
    STRUCTURE_DEFAULTS_BY_STEP,
    TOKEN_PATTERN,
)
from app.content.models import (
    ConfigType,
    EmailStructure,
    EmailStructureStep,
    SectionKind,
    StructureSection,
)
from app.content.versions import (
    ConfigNotFoundError,
    ConfigValidationError,
    list_versions,
    load_version_snapshot,
    record_config_change,
    require_permission,
)
from app.core.models import User
from app.core.permissions import Permission

# Fixed messages for the 422 answers; none repeats what the admin typed.
UNKNOWN_SECTION_MESSAGE = "The structure has no section with that name."
DUPLICATE_SECTION_MESSAGE = "Each section may appear only once in one request."
FIXED_TEXT_ONLY_MESSAGE = "A fixed section can only have its text changed."
UNKNOWN_TOKEN_MESSAGE = "Fixed text may contain only the known placeholders."
FOOTER_MESSAGE = "The footer must keep the unsubscribe line."
WORD_LIMIT_ORDER_MESSAGE = "The minimum word count cannot exceed the maximum."
UNRESTORABLE_VERSION_MESSAGE = "That version is incomplete and cannot be restored."


def structure_snapshot(
    structure: EmailStructure, sections: list[StructureSection]
) -> dict[str, object]:
    """A structure's values, sections included, as stored in a ConfigVersion."""
    return {
        "step": structure.step.value,
        "name": structure.name,
        "min_words": structure.min_words,
        "max_words": structure.max_words,
        "sections": [
            {
                "name": section.name,
                "position": section.position,
                "kind": section.kind.value,
                "content": section.content,
                "max_chars": section.max_chars,
                "is_optional": section.is_optional,
            }
            for section in sections
        ],
    }


def _load_structure(db: Session, step: EmailStructureStep, *, lock: bool = False) -> EmailStructure:
    """Load one structure by step, locked for update when it is about to change.

    Raises:
        ConfigNotFoundError: no such structure exists (the defaults were not seeded).
    """
    statement = select(EmailStructure).where(EmailStructure.step == step)
    if lock:
        statement = statement.with_for_update()
    structure = db.scalars(statement).first()
    if structure is None:
        raise ConfigNotFoundError
    return structure


def _load_sections(db: Session, structure: EmailStructure) -> list[StructureSection]:
    """The structure's sections in email order."""
    return list(
        db.scalars(
            select(StructureSection)
            .where(StructureSection.structure_id == structure.id)
            .order_by(StructureSection.position)
        )
    )


def _response(structure: EmailStructure, sections: list[StructureSection]) -> StructureResponse:
    """Build the API shape of a structure."""
    return StructureResponse(
        id=structure.id,
        step=structure.step,
        name=structure.name,
        min_words=structure.min_words,
        max_words=structure.max_words,
        sections=[
            SectionResponse.model_validate(section, from_attributes=True) for section in sections
        ],
        created_at=structure.created_at,
        updated_at=structure.updated_at,
    )


def list_structures(db: Session, actor: User) -> StructureListResponse:
    """The three structures in sequence order (every role may read, D-113).

    Raises:
        PermissionDeniedError: the actor may not view content settings.
    """
    require_permission(actor, Permission.VIEW_CONTENT_CONFIG)
    order = list(EmailStructureStep)
    structures = sorted(db.scalars(select(EmailStructure)).all(), key=lambda s: order.index(s.step))
    return StructureListResponse(
        structures=[_response(s, _load_sections(db, s)) for s in structures]
    )


def get_structure(db: Session, actor: User, step: EmailStructureStep) -> StructureResponse:
    """Return one structure with its sections (every role may read, D-113).

    Raises:
        PermissionDeniedError: the actor may not view content settings.
        ConfigNotFoundError: the structure was never seeded.
    """
    require_permission(actor, Permission.VIEW_CONTENT_CONFIG)
    structure = _load_structure(db, step)
    return _response(structure, _load_sections(db, structure))


def validate_fixed_text(section_name: str, content: str) -> None:
    """Check the text of a fixed section against the placeholder and footer rules.

    Args:
        section_name: The section's stable name (the footer has an extra rule).
        content: The new fixed text.

    Raises:
        ConfigValidationError: the text has a placeholder the composer does not know, a stray
            brace, or (for the footer) lacks the unsubscribe word.
    """
    if any(token not in ALLOWED_FIXED_TOKENS for token in TOKEN_PATTERN.findall(content)):
        raise ConfigValidationError(UNKNOWN_TOKEN_MESSAGE)
    # What is left after removing the known placeholders must hold no brace at all.
    leftover = TOKEN_PATTERN.sub("", content)
    if "{" in leftover or "}" in leftover:
        raise ConfigValidationError(UNKNOWN_TOKEN_MESSAGE)
    if section_name == FOOTER_SECTION_NAME and FOOTER_REQUIRED_WORD not in content.lower():
        raise ConfigValidationError(FOOTER_MESSAGE)


def _validate_section_change(section: StructureSection, change: SectionUpdate) -> None:
    """Check one section change without applying it.

    Raises:
        ConfigValidationError: the change breaks a fixed-section or footer rule.
    """
    if section.kind is SectionKind.FIXED:
        if change.max_chars is not None or change.is_optional is not None:
            raise ConfigValidationError(FIXED_TEXT_ONLY_MESSAGE)
        if change.content is not None:
            validate_fixed_text(section.name, change.content)


def _apply_section_change(section: StructureSection, change: SectionUpdate) -> bool:
    """Apply an already validated section change and say whether anything actually changed."""
    values: Mapping[str, object] = {
        "content": change.content,
        "max_chars": change.max_chars,
        "is_optional": change.is_optional,
    }
    changed = False
    for field, value in values.items():
        if value is not None and getattr(section, field) != value:
            setattr(section, field, value)
            changed = True
    return changed


def update_structure(
    db: Session,
    actor: User,
    step: EmailStructureStep,
    data: StructureUpdate,
    *,
    ip_address: str | None = None,
) -> StructureResponse:
    """Change a structure's word limits and/or some of its sections (admin only).

    Everything is validated before anything is saved, and nothing is written or audited when
    the request changes nothing.

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        ConfigNotFoundError: the structure was never seeded.
        ConfigValidationError: an unknown or repeated section name, more than text changed on a
            fixed section, an unknown placeholder, a footer without "unsubscribe", or a minimum
            word count above the maximum.
    """
    require_permission(actor, Permission.EDIT_CONTENT_CONFIG)
    structure = _load_structure(db, step, lock=True)
    sections = _load_sections(db, structure)
    by_name = {section.name: section for section in sections}

    new_min = data.min_words if data.min_words is not None else structure.min_words
    new_max = data.max_words if data.max_words is not None else structure.max_words
    if new_min is not None and new_min > new_max:
        raise ConfigValidationError(WORD_LIMIT_ORDER_MESSAGE)

    requested = data.sections or []
    names = [change.name for change in requested]
    if len(names) != len(set(names)):
        raise ConfigValidationError(DUPLICATE_SECTION_MESSAGE)
    if any(name not in by_name for name in names):
        raise ConfigValidationError(UNKNOWN_SECTION_MESSAGE)
    # Validate every change before applying any, so a rejected request leaves no half edit
    # behind in the session.
    for change in requested:
        _validate_section_change(by_name[change.name], change)

    changed: list[str] = []
    if new_min != structure.min_words:
        structure.min_words = new_min
        changed.append("min_words")
    if new_max != structure.max_words:
        structure.max_words = new_max
        changed.append("max_words")
    for change in requested:
        if _apply_section_change(by_name[change.name], change):
            changed.append(f"section:{change.name}")
    if not changed:
        return _response(structure, sections)

    db.flush()
    record_config_change(
        db,
        action=AuditAction.CONTENT_CONFIG_UPDATED,
        actor=actor,
        config_type=ConfigType.EMAIL_STRUCTURE,
        config_id=structure.id,
        snapshot=structure_snapshot(structure, sections),
        changed_fields=changed,
        ip_address=ip_address,
    )
    db.commit()
    return _response(structure, sections)


def restore_structure_default(
    db: Session, actor: User, step: EmailStructureStep, *, ip_address: str | None = None
) -> StructureResponse:
    """Reset one structure and all its sections to the built-in default (admin only, D-112).

    The sections are replaced wholesale so the result is exactly the default layout, whatever
    state the rows were in. Saves a version and an audit row only when the result differs from
    what was there (an unchanged copy is not a version).

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        ConfigNotFoundError: the structure was never seeded.
    """
    require_permission(actor, Permission.EDIT_CONTENT_CONFIG)
    structure = _load_structure(db, step, lock=True)
    before = structure_snapshot(structure, _load_sections(db, structure))
    defaults = STRUCTURE_DEFAULTS_BY_STEP[step]
    structure.name = defaults.name
    structure.min_words = defaults.min_words
    structure.max_words = defaults.max_words
    for old in _load_sections(db, structure):
        db.delete(old)
    db.flush()
    sections = [
        StructureSection(
            structure_id=structure.id,
            position=default.position,
            kind=default.kind,
            name=default.name,
            content=default.content,
            max_chars=default.max_chars,
            is_optional=default.is_optional,
        )
        for default in defaults.sections
    ]
    db.add_all(sections)
    db.flush()
    if structure_snapshot(structure, sections) == before:
        # Identical to what was there: keep the rows, write no version and no audit event.
        db.commit()
        return _response(structure, sections)
    record_config_change(
        db,
        action=AuditAction.CONTENT_CONFIG_RESTORED,
        actor=actor,
        config_type=ConfigType.EMAIL_STRUCTURE,
        config_id=structure.id,
        snapshot=structure_snapshot(structure, sections),
        ip_address=ip_address,
    )
    db.commit()
    return _response(structure, sections)


def _sections_from_snapshot(
    structure: EmailStructure, snapshot: Mapping[str, object]
) -> list[StructureSection]:
    """Build the section rows a saved version describes.

    Raises:
        ConfigValidationError: the saved version is incomplete or malformed.
    """
    saved_sections = snapshot.get("sections")
    if not isinstance(saved_sections, list):
        raise ConfigValidationError(UNRESTORABLE_VERSION_MESSAGE)
    try:
        return [
            StructureSection(
                structure_id=structure.id,
                position=int(saved["position"]),
                kind=SectionKind(saved["kind"]),
                name=str(saved["name"]),
                content=saved["content"],
                max_chars=saved["max_chars"],
                is_optional=bool(saved["is_optional"]),
            )
            for saved in saved_sections
        ]
    except (KeyError, TypeError, ValueError) as error:
        raise ConfigValidationError(UNRESTORABLE_VERSION_MESSAGE) from error


def restore_structure_version(
    db: Session,
    actor: User,
    step: EmailStructureStep,
    version_number: int,
    *,
    ip_address: str | None = None,
) -> StructureResponse:
    """Set one structure back to an earlier version: word limits and every section (admin only).

    Like restore-default, the sections are replaced wholesale so the result is exactly what that
    version held. The restore is saved as a new version and audited as a restore; nothing is
    saved when the structure already equals that version.

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        ConfigNotFoundError: the structure was never seeded or has no such version.
        ConfigValidationError: the saved version is incomplete and cannot be restored.
    """
    require_permission(actor, Permission.EDIT_CONTENT_CONFIG)
    structure = _load_structure(db, step, lock=True)
    snapshot = load_version_snapshot(db, ConfigType.EMAIL_STRUCTURE, structure.id, version_number)
    new_sections = _sections_from_snapshot(structure, snapshot)
    before = structure_snapshot(structure, _load_sections(db, structure))
    min_words, max_words = snapshot.get("min_words"), snapshot.get("max_words")
    if not isinstance(max_words, int) or not (min_words is None or isinstance(min_words, int)):
        raise ConfigValidationError(UNRESTORABLE_VERSION_MESSAGE)
    structure.min_words = min_words
    structure.max_words = max_words
    for old in _load_sections(db, structure):
        db.delete(old)
    db.flush()
    db.add_all(new_sections)
    db.flush()
    if structure_snapshot(structure, new_sections) == before:
        # Identical to what was there: keep the rows, write no version and no audit event.
        db.commit()
        return _response(structure, new_sections)
    record_config_change(
        db,
        action=AuditAction.CONTENT_CONFIG_RESTORED,
        actor=actor,
        config_type=ConfigType.EMAIL_STRUCTURE,
        config_id=structure.id,
        snapshot=structure_snapshot(structure, new_sections),
        ip_address=ip_address,
    )
    db.commit()
    return _response(structure, new_sections)


def structure_versions(
    db: Session, actor: User, step: EmailStructureStep
) -> ConfigVersionListResponse:
    """One structure's version history, newest first.

    Raises:
        PermissionDeniedError: the actor may not view content settings.
        ConfigNotFoundError: the structure was never seeded.
    """
    require_permission(actor, Permission.VIEW_CONTENT_CONFIG)
    structure = _load_structure(db, step)
    live = structure_snapshot(structure, _load_sections(db, structure))
    return list_versions(db, actor, ConfigType.EMAIL_STRUCTURE, structure.id, live)
