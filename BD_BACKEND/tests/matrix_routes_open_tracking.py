"""Expected permission of the open-tracking route (T-629).

Needed so the permission-matrix test knows `GET /t/o/{token}.png` is intentionally public: a
lead's mail client loads the signature logo with no session. tests/test_permission_matrix.py
merges this with the other route sets and fails if two files claim the same route. Maps
(HTTP method, path) to "public" or a capability value.
"""

OPEN_TRACKING_EXPECTED_ROUTES: dict[tuple[str, str], str] = {
    ("GET", "/t/o/{token}.png"): "public",
}
