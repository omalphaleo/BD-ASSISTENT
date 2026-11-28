"""Campaign routes under /campaigns (empty until M4-B1).

Needed so the router is mounted once in main.py during M4-0 and no feature task edits main.py
again. M4-B1 adds create, list and detail here (CREATE_CAMPAIGN for creating, VIEW_CAMPAIGNS for
reading). Owned by workstream W2.
"""

from fastapi import APIRouter

router = APIRouter(prefix="/campaigns", tags=["campaigns"])
