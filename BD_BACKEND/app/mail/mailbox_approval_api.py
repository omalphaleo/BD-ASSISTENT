"""Mailbox approval routes: pending list, approve, reject, revoke (stub, M7-B3).

Needed so `main.py` mounts the router once in M7-A0 and Developer B fills in the routes later
without touching shared files; planned for `MANAGE_MAILBOXES` (admin only). Until M7-B3 the
router has no routes, so nothing is exposed and the OpenAPI schema does not change.
"""

from fastapi import APIRouter

router = APIRouter(prefix="/mailbox-approvals", tags=["mailbox-approvals"])
