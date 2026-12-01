"""Outbox routes under /outbox: list and the as-the-recipient-sees-it view (empty in M5-A0).

Needed so the router and its prefix are mounted once in main.py; the endpoints arrive in M5-A6
(VIEW_OUTBOX; a rep sees own, a manager or admin read-only).
"""

from fastapi import APIRouter

router = APIRouter(prefix="/outbox", tags=["outbox"])
