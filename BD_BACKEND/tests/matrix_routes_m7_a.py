"""Expected permission of every M7 route owned by Developer A (empty until M7-A7).

Needed so Developer A lists the Microsoft connection routes here (connect, callback, disconnect,
own connection status) instead of editing the shared permission-matrix test, which is frozen after
M7-A0. tests/test_permission_matrix.py merges this with the other route sets and fails if two files
claim the same route. Maps (HTTP method, path) to "public" or a capability value.
"""

M7_A_EXPECTED_ROUTES: dict[tuple[str, str], str] = {}
