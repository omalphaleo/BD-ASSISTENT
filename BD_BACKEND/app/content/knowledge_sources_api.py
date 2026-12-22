"""Routes for company knowledge sources and proof-point candidates (T-607, T-611).

Needed so an admin can add a document, pasted text or a company website, watch the pipeline,
review the proof points it produced, and retire or permanently delete a source. Under
/knowledge-sources: upload, text, website (T-611), list, read, retry, resync and pages of a website
(T-611), retire, delete (T-616). Under
/knowledge-candidates: list (survivors by default, hidden ones on request), read, approve
(optionally with edited text), reject, rescue, and bulk approve and reject. Reading needs
VIEW_CONTENT_CONFIG (every role, D-113); writing needs EDIT_CONTENT_CONFIG (admin only) and the
services re-check it. Thin handlers: the rules live in knowledge_sources and
knowledge_candidates. Errors use fixed messages and never echo what was sent.
"""

import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.config import get_settings
from app.content import knowledge_candidates, knowledge_sources
from app.content.knowledge_api import get_embedding_queue
from app.content.knowledge_extract import DocumentRejectedError, DocumentRejectionKind
from app.content.knowledge_source_delete import SourceBusyError, delete_source
from app.content.knowledge_source_schemas import (
    CandidateApproveRequest,
    CandidateBulkRequest,
    CandidateBulkResponse,
    CandidateListResponse,
    CandidateResponse,
    PageListResponse,
    SourceDeleteResponse,
    SourceListResponse,
    SourceResponse,
    SourceRetireRequest,
    SourceRetireResponse,
    SourceTextCreate,
    SourceUploadResponse,
    SourceWebsiteCreate,
)
from app.content.knowledge_urls import Resolver, UrlRejectedError, system_resolver
from app.content.models import CandidateReviewState, CandidateVerdict, KnowledgePageState
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session
from app.imports.errors import StorageError, UploadErrorKind, UploadRejectedError
from app.imports.multipart import read_upload
from app.imports.schemas import UploadErrorResponse
from app.imports.storage import FileStorage, LocalDiskStorage

sources_router = APIRouter(prefix="/knowledge-sources", tags=["knowledge-sources"])
candidates_router = APIRouter(prefix="/knowledge-candidates", tags=["knowledge-candidates"])

SOURCE_NOT_FOUND_DETAIL = "Knowledge source not found"
SOURCE_STATE_DETAIL = "The knowledge source's status does not allow this action"
SOURCE_BUSY_DETAIL = (
    "This source is still being processed. Wait until it has finished, then delete it."
)
CANDIDATE_NOT_FOUND_DETAIL = "Candidate not found"
CANDIDATE_STATE_DETAIL = "The candidate's state does not allow this action"
TEXT_TOO_LARGE_DETAIL = "The text is longer than the limit."
STORAGE_FAILED_DETAIL = "The file could not be stored. Try again later."
PAGE_LIST_DEFAULT_LIMIT = 100
PAGE_LIST_MAX_LIMIT = 500
KNOWLEDGE_SUBFOLDER = "knowledge"

# HTTP status for each reason a document is refused (413 comes from the upload reader itself).
DOCUMENT_ERROR_STATUS: dict[DocumentRejectionKind, int] = {
    DocumentRejectionKind.UNSUPPORTED_TYPE: 415,
    DocumentRejectionKind.MALFORMED: 422,
    DocumentRejectionKind.NO_TEXT_LAYER: 422,
    DocumentRejectionKind.EMPTY: 422,
}
TOO_LARGE_STATUS = 413
UNUSABLE_UPLOAD_STATUS = 422

# The upload body is read by hand (to enforce the size limit while streaming), so FastAPI
# cannot see it; this documents the multipart form for openapi.json and the generated client.
UPLOAD_REQUEST_BODY: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {"file": {"type": "string", "format": "binary"}},
                }
            }
        },
    }
}

Db = Annotated[Session, Depends(get_session)]
Viewer = Annotated[User, Depends(require_permission(Permission.VIEW_CONTENT_CONFIG))]
Editor = Annotated[User, Depends(require_permission(Permission.EDIT_CONTENT_CONFIG))]


def get_knowledge_storage() -> FileStorage:
    """FastAPI dependency: the store for documents, UPLOAD_DIR/knowledge (tests override it)."""
    return LocalDiskStorage(Path(get_settings().upload_dir) / KNOWLEDGE_SUBFOLDER)


def get_url_resolver() -> Resolver:
    """FastAPI dependency: the DNS resolver for the early website address check (tests fake it)."""
    return system_resolver


def get_source_queue() -> Callable[[uuid.UUID], bool]:
    """FastAPI dependency: the function that queues the pipeline job (tests override it)."""
    return knowledge_sources.queue_source_processing


Storage = Annotated[FileStorage, Depends(get_knowledge_storage)]
SourceQueue = Annotated[Callable[[uuid.UUID], bool], Depends(get_source_queue)]
UrlResolver = Annotated[Resolver, Depends(get_url_resolver)]
EmbeddingQueue = Annotated[Callable[[uuid.UUID], bool], Depends(get_embedding_queue)]


def _client_ip(request: Request) -> str | None:
    """Client address for the audit event, if known."""
    return request.client.host if request.client else None


def _detail(status_code: int, detail: str) -> JSONResponse:
    """A fixed-message error response."""
    return JSONResponse(status_code=status_code, content={"detail": detail})


def _document_rejected(error: DocumentRejectedError) -> JSONResponse:
    """Turn a refused document into its 4xx response: a fixed message and a stable code."""
    body = UploadErrorResponse(detail=error.message, code=error.kind.value)
    return JSONResponse(status_code=DOCUMENT_ERROR_STATUS[error.kind], content=body.model_dump())


# --- Sources -----------------------------------------------------------------------------


@sources_router.post(
    "/upload",
    response_model=SourceUploadResponse,
    status_code=status.HTTP_201_CREATED,
    openapi_extra=UPLOAD_REQUEST_BODY,
    responses={
        200: {"model": SourceUploadResponse, "description": "Same content already added."},
        413: {"model": UploadErrorResponse, "description": "File larger than the limit."},
        415: {"model": UploadErrorResponse, "description": "Not a PDF, DOCX, TXT or MD file."},
        422: {"model": UploadErrorResponse, "description": "Damaged, empty or no text layer."},
    },
)
async def upload_knowledge_document(
    request: Request,
    editor: Editor,
    db: Db,
    storage: Storage,
    queue: SourceQueue,
) -> Any:
    """Upload a PDF, DOCX, TXT or MD document (multipart field 'file', at most 10 MB).

    The same content added before (and not retired) returns the existing source with 200 and
    `already_existed` true. A scanned PDF is refused with "no text layer, OCR not supported".
    """
    try:
        received = await read_upload(request, get_settings().knowledge_upload_max_bytes)
    except UploadRejectedError as error:
        body = UploadErrorResponse(detail=error.message, code=error.kind.value)
        too_large = error.kind is UploadErrorKind.TOO_LARGE
        return JSONResponse(
            status_code=TOO_LARGE_STATUS if too_large else UNUSABLE_UPLOAD_STATUS,
            content=body.model_dump(),
        )
    try:
        # Parsing and the database are blocking, so they run off the event loop.
        result = await run_in_threadpool(
            knowledge_sources.add_document,
            db,
            editor,
            source=received.file,
            sha256=received.sha256,
            filename=received.filename,
            storage=storage,
            queue=queue,
            ip_address=_client_ip(request),
        )
    except DocumentRejectedError as error:
        return _document_rejected(error)
    except StorageError:
        return _detail(status.HTTP_500_INTERNAL_SERVER_ERROR, STORAGE_FAILED_DETAIL)
    finally:
        await received.close()
    if result.already_existed:
        return JSONResponse(status_code=status.HTTP_200_OK, content=result.model_dump(mode="json"))
    return result


@sources_router.post(
    "/text",
    response_model=SourceUploadResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"model": SourceUploadResponse, "description": "Same text already added."},
        413: {"description": "The text is longer than the limit."},
        422: {"model": UploadErrorResponse, "description": "No readable text."},
    },
)
def add_knowledge_text(
    body: SourceTextCreate, request: Request, editor: Editor, db: Db, queue: SourceQueue
) -> Any:
    """Add pasted text as a source. The same text added before returns the existing source."""
    try:
        result = knowledge_sources.add_text(
            db,
            editor,
            name=body.name,
            text=body.text,
            settings=get_settings(),
            queue=queue,
            ip_address=_client_ip(request),
        )
    except knowledge_sources.SourceTooLargeError:
        return _detail(TOO_LARGE_STATUS, TEXT_TOO_LARGE_DETAIL)
    except DocumentRejectedError as error:
        return _document_rejected(error)
    if result.already_existed:
        return JSONResponse(status_code=status.HTTP_200_OK, content=result.model_dump(mode="json"))
    return result


@sources_router.post(
    "/website",
    response_model=SourceUploadResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"model": SourceUploadResponse, "description": "Same start URL already added."},
        422: {"description": "The address may not be imported (the detail says why)."},
    },
)
def add_knowledge_website(
    body: SourceWebsiteCreate,
    request: Request,
    editor: Editor,
    db: Db,
    queue: SourceQueue,
    resolver: UrlResolver,
) -> Any:
    """Import a company website: crawl it into the same pipeline as documents.

    The address is checked before anything is queued: http or https, ports 80 and 443, no
    credentials, a host name under an allowed domain, and only public IP addresses. The same
    start URL added before (and not retired) returns the existing source with 200.
    """
    try:
        result = knowledge_sources.add_website(
            db,
            editor,
            url=body.url,
            settings=get_settings(),
            resolver=resolver,
            queue=queue,
            ip_address=_client_ip(request),
        )
    except UrlRejectedError as error:
        # The message is fixed wording that never repeats the address that was sent.
        return _detail(UNUSABLE_UPLOAD_STATUS, error.message)
    if result.already_existed:
        return JSONResponse(status_code=status.HTTP_200_OK, content=result.model_dump(mode="json"))
    return result


@sources_router.get("", response_model=SourceListResponse)
def list_knowledge_sources(
    viewer: Viewer, db: Db, include_retired: bool = False
) -> SourceListResponse:
    """List sources, newest first; retired ones only when `include_retired` is true."""
    return knowledge_sources.list_sources(db, viewer, include_retired=include_retired)


@sources_router.get(
    "/{source_id}",
    response_model=SourceResponse,
    responses={404: {"description": "No such knowledge source."}},
)
def get_knowledge_source(source_id: uuid.UUID, viewer: Viewer, db: Db) -> Any:
    """Return one source with its status, note, error and candidate counts."""
    try:
        return knowledge_sources.get_source(db, viewer, source_id)
    except knowledge_sources.SourceNotFoundError:
        return _detail(status.HTTP_404_NOT_FOUND, SOURCE_NOT_FOUND_DETAIL)


@sources_router.post(
    "/{source_id}/retry",
    response_model=SourceResponse,
    responses={
        404: {"description": "No such knowledge source."},
        409: {"description": "The source did not fail, or is retired."},
    },
)
def retry_knowledge_source(
    source_id: uuid.UUID, editor: Editor, db: Db, queue: SourceQueue
) -> Any:
    """Run the pipeline again for a failed source."""
    try:
        return knowledge_sources.retry_source(db, editor, source_id, queue)
    except knowledge_sources.SourceNotFoundError:
        return _detail(status.HTTP_404_NOT_FOUND, SOURCE_NOT_FOUND_DETAIL)
    except knowledge_sources.SourceStateError:
        return _detail(status.HTTP_409_CONFLICT, SOURCE_STATE_DETAIL)


@sources_router.post(
    "/{source_id}/resync",
    response_model=SourceResponse,
    responses={
        404: {"description": "No such knowledge source."},
        409: {"description": "Not a website, retired, or still being processed."},
    },
)
def resync_knowledge_source(
    source_id: uuid.UUID, request: Request, editor: Editor, db: Db, queue: SourceQueue
) -> Any:
    """Crawl a website source again; only new or changed pages are analysed again."""
    try:
        return knowledge_sources.resync_source(
            db, editor, source_id, queue, ip_address=_client_ip(request)
        )
    except knowledge_sources.SourceNotFoundError:
        return _detail(status.HTTP_404_NOT_FOUND, SOURCE_NOT_FOUND_DETAIL)
    except knowledge_sources.SourceStateError:
        return _detail(status.HTTP_409_CONFLICT, SOURCE_STATE_DETAIL)


@sources_router.get(
    "/{source_id}/pages",
    response_model=PageListResponse,
    responses={404: {"description": "No such knowledge source."}},
)
def list_knowledge_source_pages(
    source_id: uuid.UUID,
    viewer: Viewer,
    db: Db,
    state: KnowledgePageState | None = None,
    limit: Annotated[int, Query(ge=1, le=PAGE_LIST_MAX_LIMIT)] = PAGE_LIST_DEFAULT_LIMIT,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Any:
    """The pages of a website source with state and reason (ok, skipped, failed, vanished)."""
    try:
        return knowledge_sources.list_pages(
            db, viewer, source_id, state=state, limit=limit, offset=offset
        )
    except knowledge_sources.SourceNotFoundError:
        return _detail(status.HTTP_404_NOT_FOUND, SOURCE_NOT_FOUND_DETAIL)


@sources_router.delete(
    "/{source_id}",
    response_model=SourceDeleteResponse,
    responses={
        404: {"description": "No such knowledge source."},
        409: {"description": "The source is still being processed."},
    },
)
def delete_knowledge_source(
    source_id: uuid.UUID,
    request: Request,
    editor: Editor,
    db: Db,
    storage: Storage,
    delete_approved_items: bool = False,
) -> Any:
    """Permanently delete a source with its chunks, pages and candidates (final, T-616).

    With `delete_approved_items` the approved items made from it are deleted too, except those a
    campaign draft uses, which are retired instead; otherwise they stay approved and in use.
    """
    try:
        return delete_source(
            db,
            editor,
            source_id,
            delete_approved_items=delete_approved_items,
            storage=storage,
            ip_address=_client_ip(request),
        )
    except knowledge_sources.SourceNotFoundError:
        return _detail(status.HTTP_404_NOT_FOUND, SOURCE_NOT_FOUND_DETAIL)
    except SourceBusyError:
        return _detail(status.HTTP_409_CONFLICT, SOURCE_BUSY_DETAIL)


@sources_router.post(
    "/{source_id}/retire",
    response_model=SourceRetireResponse,
    responses={
        404: {"description": "No such knowledge source."},
        409: {"description": "The source is already retired."},
    },
)
def retire_knowledge_source(
    source_id: uuid.UUID,
    body: SourceRetireRequest,
    request: Request,
    editor: Editor,
    db: Db,
    storage: Storage,
) -> Any:
    """Retire a source and its undecided candidates; `retire_approved_items` retires its items."""
    try:
        return knowledge_sources.retire_source(
            db,
            editor,
            source_id,
            retire_approved_items=body.retire_approved_items,
            storage=storage,
            ip_address=_client_ip(request),
        )
    except knowledge_sources.SourceNotFoundError:
        return _detail(status.HTTP_404_NOT_FOUND, SOURCE_NOT_FOUND_DETAIL)
    except knowledge_sources.SourceStateError:
        return _detail(status.HTTP_409_CONFLICT, SOURCE_STATE_DETAIL)


# --- Candidates --------------------------------------------------------------------------


@candidates_router.get("", response_model=CandidateListResponse)
def list_knowledge_candidates(
    viewer: Viewer,
    db: Db,
    source_id: uuid.UUID | None = None,
    verdict: CandidateVerdict = CandidateVerdict.PENDING,
    review_state: CandidateReviewState = CandidateReviewState.PENDING,
    limit: Annotated[int, Query(ge=1, le=knowledge_candidates.MAX_LIST_LIMIT)] = (
        knowledge_candidates.DEFAULT_LIST_LIMIT
    ),
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CandidateListResponse:
    """List candidates: waiting survivors by default; `verdict=auto_rejected` lists hidden ones."""
    return knowledge_candidates.list_candidates(
        db,
        viewer,
        source_id=source_id,
        verdict=verdict,
        review_state=review_state,
        limit=limit,
        offset=offset,
    )


@candidates_router.post("/bulk-approve", response_model=CandidateBulkResponse)
def bulk_approve_knowledge_candidates(
    body: CandidateBulkRequest,
    request: Request,
    editor: Editor,
    db: Db,
    queue: EmbeddingQueue,
) -> CandidateBulkResponse:
    """Approve many candidates as written; missing or already decided ones are skipped."""
    return knowledge_candidates.bulk_approve(
        db, editor, body.ids, queue, ip_address=_client_ip(request)
    )


@candidates_router.post("/bulk-reject", response_model=CandidateBulkResponse)
def bulk_reject_knowledge_candidates(
    body: CandidateBulkRequest, request: Request, editor: Editor, db: Db
) -> CandidateBulkResponse:
    """Reject many candidates; missing or already decided ones are skipped."""
    return knowledge_candidates.bulk_reject(db, editor, body.ids, ip_address=_client_ip(request))


@candidates_router.get(
    "/{candidate_id}",
    response_model=CandidateResponse,
    responses={404: {"description": "No such candidate."}},
)
def get_knowledge_candidate(candidate_id: uuid.UUID, viewer: Viewer, db: Db) -> Any:
    """Return one candidate with the source text it came from."""
    try:
        return knowledge_candidates.get_candidate(db, viewer, candidate_id)
    except knowledge_candidates.CandidateNotFoundError:
        return _detail(status.HTTP_404_NOT_FOUND, CANDIDATE_NOT_FOUND_DETAIL)


@candidates_router.post(
    "/{candidate_id}/approve",
    response_model=CandidateResponse,
    responses={
        404: {"description": "No such candidate."},
        409: {"description": "Hidden by the filters, or already decided."},
    },
)
def approve_knowledge_candidate(
    candidate_id: uuid.UUID,
    request: Request,
    editor: Editor,
    db: Db,
    queue: EmbeddingQueue,
    body: CandidateApproveRequest | None = None,
) -> Any:
    """Approve a candidate (with `text` to edit it first); it becomes an approved knowledge item."""
    try:
        return knowledge_candidates.approve_candidate(
            db,
            editor,
            candidate_id,
            queue,
            text=body.text if body else None,
            ip_address=_client_ip(request),
        )
    except knowledge_candidates.CandidateNotFoundError:
        return _detail(status.HTTP_404_NOT_FOUND, CANDIDATE_NOT_FOUND_DETAIL)
    except knowledge_candidates.CandidateStateError:
        return _detail(status.HTTP_409_CONFLICT, CANDIDATE_STATE_DETAIL)


@candidates_router.post(
    "/{candidate_id}/reject",
    response_model=CandidateResponse,
    responses={
        404: {"description": "No such candidate."},
        409: {"description": "Already decided."},
    },
)
def reject_knowledge_candidate(
    candidate_id: uuid.UUID, request: Request, editor: Editor, db: Db
) -> Any:
    """Reject a candidate; it is remembered and never shown again."""
    try:
        return knowledge_candidates.reject_candidate(
            db, editor, candidate_id, ip_address=_client_ip(request)
        )
    except knowledge_candidates.CandidateNotFoundError:
        return _detail(status.HTTP_404_NOT_FOUND, CANDIDATE_NOT_FOUND_DETAIL)
    except knowledge_candidates.CandidateStateError:
        return _detail(status.HTTP_409_CONFLICT, CANDIDATE_STATE_DETAIL)


@candidates_router.post(
    "/{candidate_id}/rescue",
    response_model=CandidateResponse,
    responses={
        404: {"description": "No such candidate."},
        409: {"description": "Not hidden, or already decided."},
    },
)
def rescue_knowledge_candidate(
    candidate_id: uuid.UUID, request: Request, editor: Editor, db: Db
) -> Any:
    """Bring a hidden (auto-rejected) candidate back into the review list."""
    try:
        return knowledge_candidates.rescue_candidate(
            db, editor, candidate_id, ip_address=_client_ip(request)
        )
    except knowledge_candidates.CandidateNotFoundError:
        return _detail(status.HTTP_404_NOT_FOUND, CANDIDATE_NOT_FOUND_DETAIL)
    except knowledge_candidates.CandidateStateError:
        return _detail(status.HTTP_409_CONFLICT, CANDIDATE_STATE_DETAIL)
