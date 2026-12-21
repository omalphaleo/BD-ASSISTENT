"""Expected permission of every M4 route that workstream W1 (content and AI) adds.

Needed so W1 lists its own routes here instead of editing the shared permission-matrix test, which
was the merge hotspot in M3 (m4.md section 20, rule 9). tests/test_permission_matrix.py merges
this with the W2 file and the M1-M3 routes, and fails if two files claim the same route.
Each entry maps (HTTP method, path) to "public" or a capability value.
"""

W1_EXPECTED_ROUTES: dict[tuple[str, str], str] = {
    ("POST", "/content/ai-assist-section"): "edit_content_config",
    # M4-A1: knowledge base. Every role reads (D-113); only the admin writes.
    ("GET", "/knowledge-items"): "view_content_config",
    ("GET", "/knowledge-items/{item_id}"): "view_content_config",
    ("POST", "/knowledge-items"): "edit_content_config",
    ("PATCH", "/knowledge-items/{item_id}"): "edit_content_config",
    ("POST", "/knowledge-items/{item_id}/approve"): "edit_content_config",
    ("POST", "/knowledge-items/{item_id}/retire"): "edit_content_config",
    # T-607: company knowledge sources and proof-point candidates. Every role reads (D-113);
    # only the admin writes.
    ("GET", "/knowledge-sources"): "view_content_config",
    ("GET", "/knowledge-sources/{source_id}"): "view_content_config",
    ("POST", "/knowledge-sources/upload"): "edit_content_config",
    ("POST", "/knowledge-sources/text"): "edit_content_config",
    ("POST", "/knowledge-sources/{source_id}/retry"): "edit_content_config",
    ("POST", "/knowledge-sources/{source_id}/retire"): "edit_content_config",
    # T-611: website import. The pages list is read-only; adding and re-syncing are admin writes.
    ("POST", "/knowledge-sources/website"): "edit_content_config",
    ("POST", "/knowledge-sources/{source_id}/resync"): "edit_content_config",
    ("GET", "/knowledge-sources/{source_id}/pages"): "view_content_config",
    # T-616: permanent delete of a source (admin write).
    ("DELETE", "/knowledge-sources/{source_id}"): "edit_content_config",
    ("GET", "/knowledge-candidates"): "view_content_config",
    ("GET", "/knowledge-candidates/{candidate_id}"): "view_content_config",
    ("POST", "/knowledge-candidates/bulk-approve"): "edit_content_config",
    ("POST", "/knowledge-candidates/bulk-reject"): "edit_content_config",
    ("POST", "/knowledge-candidates/{candidate_id}/approve"): "edit_content_config",
    ("POST", "/knowledge-candidates/{candidate_id}/reject"): "edit_content_config",
    ("POST", "/knowledge-candidates/{candidate_id}/rescue"): "edit_content_config",
    # M4-A2: voice, profiles and structures. Every role reads (D-113); only the admin writes.
    ("GET", "/content/voice"): "view_content_config",
    ("PATCH", "/content/voice"): "edit_content_config",
    ("POST", "/content/voice/restore-default"): "edit_content_config",
    ("GET", "/content/voice/versions"): "view_content_config",
    ("POST", "/content/voice/versions/{version_number}/restore"): "edit_content_config",
    ("POST", "/content/profiles/size/{key}/versions/{version_number}/restore"): (
        "edit_content_config"
    ),
    ("POST", "/content/profiles/industry/{key}/versions/{version_number}/restore"): (
        "edit_content_config"
    ),
    ("POST", "/content/structures/{step}/versions/{version_number}/restore"): (
        "edit_content_config"
    ),
    ("GET", "/content/profiles/size"): "view_content_config",
    ("PATCH", "/content/profiles/size/{key}"): "edit_content_config",
    ("POST", "/content/profiles/size/{key}/restore-default"): "edit_content_config",
    ("GET", "/content/profiles/size/{key}/versions"): "view_content_config",
    ("GET", "/content/profiles/industry"): "view_content_config",
    ("PATCH", "/content/profiles/industry/{key}"): "edit_content_config",
    ("POST", "/content/profiles/industry/{key}/restore-default"): "edit_content_config",
    ("GET", "/content/profiles/industry/{key}/versions"): "view_content_config",
    ("GET", "/content/structures"): "view_content_config",
    ("GET", "/content/structures/{step}"): "view_content_config",
    ("PATCH", "/content/structures/{step}"): "edit_content_config",
    ("POST", "/content/structures/{step}/restore-default"): "edit_content_config",
    ("GET", "/content/structures/{step}/versions"): "view_content_config",
    # T-523: the company details of the email signature (public company data: every role reads,
    # only the admin writes).
    ("GET", "/content/company-profile"): "view_content_config",
    ("PUT", "/content/company-profile"): "edit_content_config",
    # M4: AI help for the voice and profile cards (app/ai/field_assist_api.py) is listed first
    # in this dict ("/content/ai-assist-section"); admin only, like the edits it fills in.
}
