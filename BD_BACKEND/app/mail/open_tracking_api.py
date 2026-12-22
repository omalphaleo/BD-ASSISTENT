"""Public route that serves the company logo and records the load as an open (T-629).

Needed because the signature logo of every sent email points here (open tracking, option A):
`GET /t/o/<token>.png`. It must be public (a lead's mail client has no session) and must look the
same for everyone: it always answers 200 with the logo, whether the token is valid, forged,
unknown or tracking is switched off, so the route reveals nothing about which tokens exist and a
database problem never produces a broken image in a lead's inbox. A thin wrapper over
mail/open_tracking.py; no authentication, no CSRF (GET), not part of the OpenAPI schema.
"""

import logging
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.permissions import public_route
from app.db import get_session
from app.mail.open_tracking import record_open

logger = logging.getLogger(__name__)

router = APIRouter(tags=["open-tracking"])

LOGO_PATH = Path(__file__).parent / "assets" / "alphaleo-logo.png"
# no-store: caches must not answer later loads, or repeat opens would never reach us.
LOGO_HEADERS = {"Cache-Control": "no-store"}

Db = Annotated[Session, Depends(get_session)]


@lru_cache(maxsize=1)
def _logo_bytes() -> bytes:
    """The bundled logo file, read once per process."""
    return LOGO_PATH.read_bytes()


@router.get(
    "/t/o/{token}.png",
    dependencies=[Depends(public_route)],
    include_in_schema=False,
    response_class=Response,
)
def tracked_logo(
    token: str,
    db: Db,
    user_agent: Annotated[str | None, Header()] = None,
) -> Response:
    """Serve the logo; when tracking is on and the token is genuine, record one open.

    Always returns the PNG with `Cache-Control: no-store`. A failed database write is logged
    (the token is not, it identifies an email) and swallowed on purpose: the lead must still see
    the logo, and losing one open is the lesser harm.
    """
    settings = get_settings()
    if settings.open_tracking_enabled and settings.open_tracking_secret is not None:
        try:
            if record_open(db, token, settings.open_tracking_secret.get_secret_value(), user_agent):
                db.commit()
        except SQLAlchemyError:
            db.rollback()
            logger.warning("open_tracking_record_failed", exc_info=True)
    return Response(content=_logo_bytes(), media_type="image/png", headers=LOGO_HEADERS)
