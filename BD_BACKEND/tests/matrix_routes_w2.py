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
    ("POST", "/campaigns/{campaign_id}/leads"): "create_campaign",  # T-459: owner rep, draft only
    # T-222: the owning rep requests, the admin approves or sends back; approve-ready is gone.
    # Per-lead approval (T-224): the rep requests, the admin approves or sends back one lead.
    ("POST", "/campaigns/sequences/{sequence_id}/request-approval"): "request_campaign_approval",
    # T-235: the same two actions for every lead of a campaign at once, with the same permissions.
    ("POST", "/campaigns/{campaign_id}/request-approval"): "request_campaign_approval",
    ("POST", "/campaigns/{campaign_id}/approve-all"): "approve_draft",
    ("POST", "/sequences/{sequence_id}/approve"): "approve_draft",
    ("POST", "/sequences/{sequence_id}/send-back"): "reject_drafts",
    # T-218: files sent with the first email; view for all roles, change for reps and admins.
    ("GET", "/campaigns/{campaign_id}/attachments"): "view_campaigns",
    ("POST", "/campaigns/{campaign_id}/attachments"): "manage_campaign_attachments",
    ("DELETE", "/campaigns/{campaign_id}/attachments/{attachment_id}"): (
        "manage_campaign_attachments"
    ),
    ("GET", "/campaigns/{campaign_id}/attachments/{attachment_id}/download"): "view_campaigns",
    ("GET", "/campaigns"): "view_campaigns",
    ("GET", "/campaigns/{campaign_id}"): "view_campaigns",
    ("GET", "/campaigns/{campaign_id}/leads"): "view_campaigns",  # M4-B3
    # M4-B4: reading is for every role (a rep sees own, others read-only); editing and
    # regenerating and rejecting a sequence need edit_draft (the service keeps rejecting
    # owner-only); approving and sending back one lead are admin-only (T-224, see above).
    ("GET", "/sequences"): "view_campaigns",
    ("GET", "/sequences/{sequence_id}"): "view_campaigns",
    ("PATCH", "/sequences/{sequence_id}/emails/{step}"): "edit_draft",
    ("POST", "/sequences/{sequence_id}/emails/{step}/ai-assist"): "edit_draft",
    ("PUT", "/sequences/{sequence_id}/emails/{step}/checks/{check}/ignore"): "edit_draft",
    ("POST", "/sequences/{sequence_id}/regenerate"): "edit_draft",
    ("POST", "/sequences/{sequence_id}/reject"): "edit_draft",
    # T-351: the owning rep takes a cancel back (the service keeps it owner-only).
    ("POST", "/sequences/{sequence_id}/undo-rejection"): "edit_draft",
}
