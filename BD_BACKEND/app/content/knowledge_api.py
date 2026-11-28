"""Knowledge item routes under /knowledge-items (empty until M4-A1).

Needed so the router is mounted once in main.py during M4-0 and no feature task edits main.py
again. M4-A1 adds list, create, edit, approve and retire here (VIEW_CONTENT_CONFIG for reading,
EDIT_CONTENT_CONFIG for writing). Owned by workstream W1.
"""

from fastapi import APIRouter

router = APIRouter(prefix="/knowledge-items", tags=["knowledge-items"])
