"""Microsoft mailbox connection routes: connect, callback, disconnect, own status (stub, M7-A7).

Needed so `main.py` mounts the router once in M7-A0 and Developer A fills in the routes later
without touching shared files; planned for `CONNECT_OWN_MAILBOX` (rep and admin, own mailbox
only). Until M7-A7 the router has no routes, so nothing is exposed and the OpenAPI schema does
not change.
"""

from fastapi import APIRouter

router = APIRouter(prefix="/mailbox-connections", tags=["mailbox-connections"])
