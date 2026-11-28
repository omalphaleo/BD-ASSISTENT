"""Sequence review routes under /sequences (empty until M4-B4).

Needed so the router is mounted once in main.py during M4-0 and no feature task edits main.py
again. M4-B4 adds edit, regenerate, approve, reject, undo and bulk approve here (EDIT_DRAFT and
APPROVE_DRAFT, owner only; managers and admins read through VIEW_ALL_DRAFTS). Owned by W2.
"""

from fastapi import APIRouter

router = APIRouter(prefix="/sequences", tags=["sequences"])
