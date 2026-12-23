"""HTTP middleware that adds one row per API request to the daily call log (T-687).

Needed so every request's path, user, status and duration can be read in one place; app.main
installs it. It changes nothing about the request or the response.
"""

import time
from collections.abc import Awaitable, Callable

from fastapi import Request, Response

from app.core.daily_call_logger import current_request_id, log_call, new_request_id

# Polled or static pages that would drown the real requests.
SKIPPED_PATHS = frozenset({"/health", "/docs", "/redoc", "/openapi.json", "/favicon.ico"})
FIRST_ERROR_STATUS = 400


def _log_request(
    request: Request, request_id: str, started: float, status_code: int, notes: str | None = None
) -> None:
    """Write the row. The route's template is used, so IDs and tokens in URLs stay out."""
    route = request.scope.get("route")
    path = getattr(route, "path", None) or request.url.path
    log_call(
        call_type="HTTP_API",
        action=f"{request.method} {path}",
        status="SUCCESS" if status_code < FIRST_ERROR_STATUS else "ERROR",
        status_code=status_code,
        latency_ms=(time.perf_counter() - started) * 1000,
        # Set by core.dependencies once the session cookie has been resolved.
        user=getattr(request.state, "user_id", "anonymous"),
        notes=notes,
        request_id=request_id,
    )


async def log_requests(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Time the request and log it, including one that ends in an unhandled exception.

    Raises:
        Exception: whatever the route raised, unchanged, after it is logged.
    """
    if request.method == "OPTIONS" or request.url.path in SKIPPED_PATHS:
        return await call_next(request)
    request_id = new_request_id()
    request.state.request_id = request_id
    token = current_request_id.set(request_id)
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception as error:
        # Only the class: an exception message can hold submitted values.
        _log_request(request, request_id, started, 500, type(error).__name__)
        raise
    else:
        _log_request(request, request_id, started, response.status_code)
        return response
    finally:
        current_request_id.reset(token)
