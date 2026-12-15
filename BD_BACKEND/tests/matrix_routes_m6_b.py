"""Expected permission of every M6 route owned by Developer B (filled by M6-B5).

Needed so Developer B lists the reply-settings routes here instead of editing the shared
permission-matrix test, which is frozen after M6-A0. tests/test_permission_matrix.py merges this
with the other route sets and fails if two files claim the same route. Maps (HTTP method, path)
to "public" or a capability value. Empty until the routes exist.
"""

M6_B_EXPECTED_ROUTES: dict[tuple[str, str], str] = {
    ("GET", "/admin/reply-settings"): "manage_reply_settings",
    ("PUT", "/admin/reply-settings"): "manage_reply_settings",
}
