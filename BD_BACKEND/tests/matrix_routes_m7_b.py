"""Expected permission of every M7 route owned by Developer B (the approval routes, M7-B3).

Needed so Developer B lists the mailbox approval routes here (pending list, approve, reject,
revoke) instead of editing the shared permission-matrix test, which is frozen after M7-A0.
tests/test_permission_matrix.py merges this with the other route sets and fails if two files claim
the same route. Maps (HTTP method, path) to "public" or a capability value.
"""

M7_B_EXPECTED_ROUTES: dict[tuple[str, str], str] = {
    ("GET", "/mailbox-approvals"): "manage_mailboxes",
    ("POST", "/mailbox-approvals/{mailbox_id}/approve"): "manage_mailboxes",
    ("POST", "/mailbox-approvals/{mailbox_id}/reject"): "manage_mailboxes",
    ("POST", "/mailbox-approvals/{mailbox_id}/revoke"): "manage_mailboxes",
}
