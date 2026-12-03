"""Expected permission of every M4 route that workstream W2 (campaigns and review) adds.

Needed so W2 lists its own routes here instead of editing the shared permission-matrix test, which
was the merge hotspot in M3 (m4.md section 20, rule 9). tests/test_permission_matrix.py merges
this with the W1 file and the M1-M3 routes, and fails if two files claim the same route.
Each entry maps (HTTP method, path) to "public" or a capability value.
"""

W2_EXPECTED_ROUTES: dict[tuple[str, str], str] = {
    # M4-B1: creating and submitting are rep-only; the owner is re-checked in the service.
    ("POST", "/campaigns"): "create_campaign",
    ("POST", "/campaigns/{campaign_id}/submit"): "create_campaign",
    ("POST", "/campaigns/{campaign_id}/retry"): "create_campaign",  # M4-B3
    ("POST", "/campaigns/{campaign_id}/approve-ready"): "approve_draft",
    ("GET", "/campaigns"): "view_campaigns",
    ("GET", "/campaigns/{campaign_id}"): "view_campaigns",
    ("GET", "/campaigns/{campaign_id}/leads"): "view_campaigns",  # M4-B3
    # M4-B4: reading is for every role (a rep sees own, others read-only); editing and
    # regenerating need edit_draft, the approval actions approve_draft (both reps only).
    ("GET", "/sequences"): "view_campaigns",
    ("GET", "/sequences/{sequence_id}"): "view_campaigns",
    ("PATCH", "/sequences/{sequence_id}/emails/{step}"): "edit_draft",
    ("POST", "/sequences/{sequence_id}/emails/{step}/ai-assist"): "edit_draft",
    ("POST", "/sequences/{sequence_id}/regenerate"): "edit_draft",
    ("POST", "/sequences/{sequence_id}/approve"): "approve_draft",
    ("POST", "/sequences/{sequence_id}/reject"): "approve_draft",
    ("POST", "/sequences/{sequence_id}/undo-approval"): "approve_draft",
    ("POST", "/sequences/bulk-approve"): "approve_draft",
}
