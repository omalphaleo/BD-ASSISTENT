"""Expected permission of every M4 route that workstream W1 (content and AI) adds.

Needed so W1 lists its own routes here instead of editing the shared permission-matrix test, which
was the merge hotspot in M3 (m4.md section 20, rule 9). tests/test_permission_matrix.py merges
this with the W2 file and the M1-M3 routes, and fails if two files claim the same route.
Each entry maps (HTTP method, path) to "public" or a capability value.
"""

W1_EXPECTED_ROUTES: dict[tuple[str, str], str] = {
    # M4-A1 and M4-A2 add their routes here, for example
    # ("GET", "/knowledge-items"): "view_content_config".
}
