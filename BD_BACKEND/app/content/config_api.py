"""Voice, profile and structure routes under /content (empty until M4-A2).

Needed so the router is mounted once in main.py during M4-0 and no feature task edits main.py
again. M4-A2 adds voice, size and industry profiles, email structures, version history and
restore defaults here (everyone reads, only admins edit, D-113). Owned by workstream W1.
"""

from fastapi import APIRouter

router = APIRouter(prefix="/content", tags=["content"])
