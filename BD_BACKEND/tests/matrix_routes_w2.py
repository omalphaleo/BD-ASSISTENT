"""Expected permission of every M4 route that workstream W2 (campaigns and review) adds.

Needed so W2 lists its own routes here instead of editing the shared permission-matrix test, which
was the merge hotspot in M3 (m4.md section 20, rule 9). tests/test_permission_matrix.py merges
this with the W1 file and the M1-M3 routes, and fails if two files claim the same route.
Each entry maps (HTTP method, path) to "public" or a capability value.
"""

W2_EXPECTED_ROUTES: dict[tuple[str, str], str] = {
    # M4-B1 and M4-B4 add their routes here, e.g. ("POST", "/campaigns"): "create_campaign".
}
