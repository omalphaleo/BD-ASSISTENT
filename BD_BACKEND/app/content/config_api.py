"""Voice, profile, structure and company-details routes under /content (M4-A2, T-523).

Needed so every BD user can read the writing settings (D-113) and only an admin can change,
restore or review them (D-112). Thin handlers: the rules live in voice_profiles.py, structures.py
and versions.py. Reading needs VIEW_CONTENT_CONFIG (every role); writing needs
EDIT_CONTENT_CONFIG (admin only), and each service re-checks it. A missing item answers 404 and a
broken content rule 422, both with fixed messages that never echo what was sent. Owned by
workstream W1.
"""

import functools
from collections.abc import Callable
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.content import company_profile, structures, voice_profiles
from app.content.config_schemas import (
    CompanyProfileResponse,
    CompanyProfileUpdate,
    ConfigVersionListResponse,
    IndustryProfileListResponse,
    IndustryProfileResponse,
    ProfileGuidanceUpdate,
    SizeProfileListResponse,
    SizeProfileResponse,
    StructureListResponse,
    StructureResponse,
    StructureUpdate,
    VoiceResponse,
    VoiceUpdate,
)
from app.content.models import EmailStructureStep, IndustryProfileKey, SizeProfileKey
from app.content.versions import ConfigNotFoundError, ConfigValidationError
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session

router = APIRouter(prefix="/content", tags=["content"])

NOT_FOUND_DETAIL = "Content setting not found"
CONFLICT_DETAIL = "The company details changed since you opened them. Reload and try again."
# HTTP 422 as a number: the named constant was renamed between Starlette versions.
UNPROCESSABLE = 422

Db = Annotated[Session, Depends(get_session)]
Viewer = Annotated[User, Depends(require_permission(Permission.VIEW_CONTENT_CONFIG))]
Editor = Annotated[User, Depends(require_permission(Permission.EDIT_CONTENT_CONFIG))]

NOT_FOUND_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {"description": "The setting does not exist (the defaults were not seeded)."}
}
EDIT_RESPONSES: dict[int | str, dict[str, Any]] = {
    **NOT_FOUND_RESPONSES,
    422: {"description": "The change breaks a content rule."},
}


def _client_ip(request: Request) -> str | None:
    """Client address for the audit event, if known."""
    return request.client.host if request.client else None


def _map_errors(handler: Callable[..., Any]) -> Callable[..., Any]:
    """Turn the services' two content errors into fixed-message 404 and 422 answers."""

    @functools.wraps(handler)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return handler(*args, **kwargs)
        except ConfigNotFoundError:
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND, content={"detail": NOT_FOUND_DETAIL}
            )
        except ConfigValidationError as error:
            # The message is fixed text chosen by the service and never repeats the input.
            return JSONResponse(status_code=UNPROCESSABLE, content={"detail": str(error)})
        except company_profile.CompanyProfileConflictError:
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT, content={"detail": CONFLICT_DETAIL}
            )

    return wrapper


# --- Voice ---


@router.get("/voice", response_model=VoiceResponse, responses=NOT_FOUND_RESPONSES)
@_map_errors
def get_voice(viewer: Viewer, db: Db) -> Any:
    """Return the global voice."""
    return voice_profiles.get_voice(db, viewer)


@router.patch("/voice", response_model=VoiceResponse, responses=EDIT_RESPONSES)
@_map_errors
def update_voice(body: VoiceUpdate, request: Request, editor: Editor, db: Db) -> Any:
    """Change the voice's text and/or banned words (admin only)."""
    return voice_profiles.update_voice(db, editor, body, ip_address=_client_ip(request))


@router.post("/voice/restore-default", response_model=VoiceResponse, responses=NOT_FOUND_RESPONSES)
@_map_errors
def restore_voice_default(request: Request, editor: Editor, db: Db) -> Any:
    """Reset the voice to the built-in default (admin only)."""
    return voice_profiles.restore_voice_default(db, editor, ip_address=_client_ip(request))


@router.post(
    "/voice/versions/{version_number}/restore",
    response_model=VoiceResponse,
    responses=EDIT_RESPONSES,
)
@_map_errors
def restore_voice_version(version_number: int, request: Request, editor: Editor, db: Db) -> Any:
    """Set the voice back to an earlier version (admin only)."""
    return voice_profiles.restore_voice_version(
        db, editor, version_number, ip_address=_client_ip(request)
    )


@router.get(
    "/voice/versions", response_model=ConfigVersionListResponse, responses=NOT_FOUND_RESPONSES
)
@_map_errors
def get_voice_versions(viewer: Viewer, db: Db) -> Any:
    """The voice's version history, newest first."""
    return voice_profiles.voice_versions(db, viewer)


# --- Size profiles ---


@router.get("/profiles/size", response_model=SizeProfileListResponse)
def list_size_profiles(viewer: Viewer, db: Db) -> SizeProfileListResponse:
    """Every size profile, smallest band first."""
    return voice_profiles.list_size_profiles(db, viewer)


@router.patch("/profiles/size/{key}", response_model=SizeProfileResponse, responses=EDIT_RESPONSES)
@_map_errors
def update_size_profile(
    key: SizeProfileKey, body: ProfileGuidanceUpdate, request: Request, editor: Editor, db: Db
) -> Any:
    """Change one size profile's guidance text (admin only); the range is fixed."""
    return voice_profiles.update_size_profile(db, editor, key, body, ip_address=_client_ip(request))


@router.post(
    "/profiles/size/{key}/restore-default",
    response_model=SizeProfileResponse,
    responses=NOT_FOUND_RESPONSES,
)
@_map_errors
def restore_size_profile_default(
    key: SizeProfileKey, request: Request, editor: Editor, db: Db
) -> Any:
    """Reset one size profile to the built-in default (admin only)."""
    return voice_profiles.restore_size_profile_default(
        db, editor, key, ip_address=_client_ip(request)
    )


@router.post(
    "/profiles/size/{key}/versions/{version_number}/restore",
    response_model=SizeProfileResponse,
    responses=EDIT_RESPONSES,
)
@_map_errors
def restore_size_profile_version(
    key: SizeProfileKey, version_number: int, request: Request, editor: Editor, db: Db
) -> Any:
    """Set one size profile back to an earlier version (admin only)."""
    return voice_profiles.restore_size_profile_version(
        db, editor, key, version_number, ip_address=_client_ip(request)
    )


@router.get(
    "/profiles/size/{key}/versions",
    response_model=ConfigVersionListResponse,
    responses=NOT_FOUND_RESPONSES,
)
@_map_errors
def get_size_profile_versions(key: SizeProfileKey, viewer: Viewer, db: Db) -> Any:
    """One size profile's version history, newest first."""
    return voice_profiles.size_profile_versions(db, viewer, key)


# --- Industry profiles ---


@router.get("/profiles/industry", response_model=IndustryProfileListResponse)
def list_industry_profiles(viewer: Viewer, db: Db) -> IndustryProfileListResponse:
    """Every industry profile in the agreed order, General last."""
    return voice_profiles.list_industry_profiles(db, viewer)


@router.patch(
    "/profiles/industry/{key}", response_model=IndustryProfileResponse, responses=EDIT_RESPONSES
)
@_map_errors
def update_industry_profile(
    key: IndustryProfileKey,
    body: ProfileGuidanceUpdate,
    request: Request,
    editor: Editor,
    db: Db,
) -> Any:
    """Change one industry profile's guidance text (admin only)."""
    return voice_profiles.update_industry_profile(
        db, editor, key, body, ip_address=_client_ip(request)
    )


@router.post(
    "/profiles/industry/{key}/restore-default",
    response_model=IndustryProfileResponse,
    responses=NOT_FOUND_RESPONSES,
)
@_map_errors
def restore_industry_profile_default(
    key: IndustryProfileKey, request: Request, editor: Editor, db: Db
) -> Any:
    """Reset one industry profile to the built-in default (admin only)."""
    return voice_profiles.restore_industry_profile_default(
        db, editor, key, ip_address=_client_ip(request)
    )


@router.post(
    "/profiles/industry/{key}/versions/{version_number}/restore",
    response_model=IndustryProfileResponse,
    responses=EDIT_RESPONSES,
)
@_map_errors
def restore_industry_profile_version(
    key: IndustryProfileKey, version_number: int, request: Request, editor: Editor, db: Db
) -> Any:
    """Set one industry profile back to an earlier version (admin only)."""
    return voice_profiles.restore_industry_profile_version(
        db, editor, key, version_number, ip_address=_client_ip(request)
    )


@router.get(
    "/profiles/industry/{key}/versions",
    response_model=ConfigVersionListResponse,
    responses=NOT_FOUND_RESPONSES,
)
@_map_errors
def get_industry_profile_versions(key: IndustryProfileKey, viewer: Viewer, db: Db) -> Any:
    """One industry profile's version history, newest first."""
    return voice_profiles.industry_profile_versions(db, viewer, key)


# --- Email structures ---


@router.get("/structures", response_model=StructureListResponse)
def list_structures(viewer: Viewer, db: Db) -> StructureListResponse:
    """The three email structures in sequence order."""
    return structures.list_structures(db, viewer)


@router.get("/structures/{step}", response_model=StructureResponse, responses=NOT_FOUND_RESPONSES)
@_map_errors
def get_structure(step: EmailStructureStep, viewer: Viewer, db: Db) -> Any:
    """Return one structure with its sections."""
    return structures.get_structure(db, viewer, step)


@router.patch("/structures/{step}", response_model=StructureResponse, responses=EDIT_RESPONSES)
@_map_errors
def update_structure(
    step: EmailStructureStep, body: StructureUpdate, request: Request, editor: Editor, db: Db
) -> Any:
    """Change a structure's word limits and/or section text (admin only)."""
    return structures.update_structure(db, editor, step, body, ip_address=_client_ip(request))


@router.post(
    "/structures/{step}/restore-default",
    response_model=StructureResponse,
    responses=NOT_FOUND_RESPONSES,
)
@_map_errors
def restore_structure_default(
    step: EmailStructureStep, request: Request, editor: Editor, db: Db
) -> Any:
    """Reset one structure and its sections to the built-in default (admin only)."""
    return structures.restore_structure_default(db, editor, step, ip_address=_client_ip(request))


@router.post(
    "/structures/{step}/versions/{version_number}/restore",
    response_model=StructureResponse,
    responses=EDIT_RESPONSES,
)
@_map_errors
def restore_structure_version(
    step: EmailStructureStep, version_number: int, request: Request, editor: Editor, db: Db
) -> Any:
    """Set one structure back to an earlier version (admin only)."""
    return structures.restore_structure_version(
        db, editor, step, version_number, ip_address=_client_ip(request)
    )


@router.get(
    "/structures/{step}/versions",
    response_model=ConfigVersionListResponse,
    responses=NOT_FOUND_RESPONSES,
)
@_map_errors
def get_structure_versions(step: EmailStructureStep, viewer: Viewer, db: Db) -> Any:
    """One structure's version history, newest first."""
    return structures.structure_versions(db, viewer, step)


# --- Company details (the email signature, T-523) ---


def _company_response(state: company_profile.CompanyProfileState) -> CompanyProfileResponse:
    """Build the API shape of the company details."""
    return CompanyProfileResponse(**asdict(state.profile), version=state.version)


@router.get("/company-profile", response_model=CompanyProfileResponse)
def get_company_profile(viewer: Viewer, db: Db) -> CompanyProfileResponse:
    """The company details used in the email signature (public company data; every role reads)."""
    return _company_response(company_profile.get_company_profile(db, viewer))


@router.put(
    "/company-profile",
    response_model=CompanyProfileResponse,
    responses={
        409: {"description": "The details changed since they were loaded."},
        422: {"description": "A value breaks a rule (https only, LinkedIn host, image type, ...)."},
    },
)
@_map_errors
def update_company_profile(
    body: CompanyProfileUpdate, request: Request, editor: Editor, db: Db
) -> Any:
    """Save the company details (admin only); a stale version answers 409."""
    values = body.model_dump(exclude={"version"})
    state = company_profile.update_company_profile(
        db, editor, values, body.version, ip_address=_client_ip(request)
    )
    return _company_response(state)
