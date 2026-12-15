"""Expected permission of every M6 route owned by Developer A (filled by M6-A7).

Needed so Developer A lists the reply routes here instead of editing the shared permission-matrix
test, which is frozen after M6-A0. tests/test_permission_matrix.py merges this with the other
route sets and fails if two files claim the same route. Maps (HTTP method, path) to "public" or a
capability value. Who may act on one reply (campaign owner or lead owner) is object-level and
covered by test_mail_replies_api.py.
"""

M6_A_EXPECTED_ROUTES: dict[tuple[str, str], str] = {
    ("GET", "/replies"): "view_replies",
    ("GET", "/replies/{reply_id}"): "view_replies",
    ("POST", "/replies/{reply_id}/handled"): "handle_reply",
    ("POST", "/replies/{reply_id}/label"): "handle_reply",
    ("POST", "/replies/simulate"): "simulate_reply",
}
