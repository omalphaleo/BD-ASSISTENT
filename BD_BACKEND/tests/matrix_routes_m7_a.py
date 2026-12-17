"""Expected permission of every M7 route owned by Developer A (the Microsoft connection routes).

Needed so Developer A lists the Microsoft connection routes here (connect, callback, disconnect,
own connection status) instead of editing the shared permission-matrix test, which is frozen after
M7-A0. tests/test_permission_matrix.py merges this with the other route sets and fails if two files
claim the same route. Maps (HTTP method, path) to "public" or a capability value. The callback is
not public: Microsoft sends the user's own browser back, with their session cookie.
"""

M7_A_EXPECTED_ROUTES: dict[tuple[str, str], str] = {
    ("GET", "/mailbox-connections"): "connect_own_mailbox",
    ("POST", "/mailbox-connections/connect"): "connect_own_mailbox",
    ("GET", "/api/mail/oauth/callback"): "connect_own_mailbox",
    ("POST", "/mailbox-connections/{mailbox_id}/disconnect"): "connect_own_mailbox",
    ("POST", "/mailbox-connections/{mailbox_id}/make-primary"): "connect_own_mailbox",
}
