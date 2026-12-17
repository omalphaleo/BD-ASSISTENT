"""Expected permission of every M5 route (each M5 task fills in its own routes).

Needed so M5 endpoint tasks list their routes here instead of editing the shared
permission-matrix test, which is frozen after M5-A0 (m5.md section 12, rule 1).
tests/test_permission_matrix.py merges this with the M1-M4 routes and fails if two files claim
the same route. Each entry maps (HTTP method, path) to "public" or a capability value.
"""

M5_EXPECTED_ROUTES: dict[tuple[str, str], str] = {
    # M5-A1: sending settings. Writes are admin only; the limits read is rep and admin (T-547).
    ("GET", "/sending/limits"): "view_sending_limits",
    ("PUT", "/sending/limits"): "manage_sending_limits",
    ("GET", "/sending/test-recipients"): "manage_sending_limits",
    ("PUT", "/sending/test-recipients"): "manage_sending_limits",
    # M5-A3: global default time zone. Writes admin only; the read is rep and admin (T-547).
    ("GET", "/sending/default-timezone"): "view_sending_limits",
    ("PUT", "/sending/default-timezone"): "manage_sending_limits",
    ("GET", "/sending/mailboxes"): "manage_mailboxes",
    ("POST", "/sending/mailboxes"): "manage_mailboxes",
    ("PATCH", "/sending/mailboxes/{mailbox_id}"): "manage_mailboxes",
    # Multiple mailboxes per rep: a rep lists their own and picks one per campaign.
    ("GET", "/sending/own-mailboxes"): "create_campaign",
    ("PUT", "/campaigns/{campaign_id}/mailbox"): "create_campaign",
    # Start slots: the rep picks a 15-minute start time on Start or Resume.
    ("GET", "/campaigns/available-slots"): "create_campaign",
    # M5-A2: persistent test clock. Writes admin only; the read is rep and admin (T-547).
    ("GET", "/test-clock"): "manage_test_clock",
    ("PUT", "/test-clock"): "manage_test_clock",
    ("POST", "/test-clock/advance"): "manage_test_clock",
    ("POST", "/test-clock/reset"): "manage_test_clock",
    # M5-A4: campaign operation. Owner rep only to change; the estimate is read-only for others.
    ("POST", "/campaigns/{campaign_id}/start"): "operate_campaign",
    ("POST", "/campaigns/{campaign_id}/pause"): "control_campaign_run",
    ("POST", "/campaigns/{campaign_id}/resume"): "control_campaign_run",
    ("GET", "/campaigns/{campaign_id}/estimate"): "view_outbox",
    # T-358: per-campaign sending-settings override. The owner rep sets and clears it, only an
    # admin decides it, every role may read the comparison (a rep: own campaigns).
    ("GET", "/campaigns/sending-defaults"): "create_campaign",
    ("GET", "/campaigns/{campaign_id}/settings-override"): "view_campaigns",
    ("PUT", "/campaigns/{campaign_id}/settings-override"): "create_campaign",
    ("DELETE", "/campaigns/{campaign_id}/settings-override"): "create_campaign",
    ("POST", "/campaigns/{campaign_id}/settings-override/approve"): "review_setting_override",
    ("POST", "/campaigns/{campaign_id}/settings-override/reject"): "review_setting_override",
    # Execution monitor: live reads for every role (rep: own), edit by the owner, approve by admin.
    ("GET", "/campaigns/{campaign_id}/monitor"): "view_outbox",
    ("GET", "/campaigns/{campaign_id}/queue"): "view_outbox",
    ("GET", "/campaigns/{campaign_id}/activity"): "view_outbox",
    ("GET", "/campaigns/{campaign_id}/messages/{message_id}"): "view_outbox",
    ("PATCH", "/campaigns/{campaign_id}/messages/{message_id}"): "control_campaign_run",
    ("GET", "/campaigns/{campaign_id}/messages/{message_id}/inspect"): "view_outbox",
    ("PATCH", "/campaigns/{campaign_id}/messages/{message_id}/sections"): "control_campaign_run",
    (
        "PUT",
        "/campaigns/{campaign_id}/messages/{message_id}/checks/{check}/ignore",
    ): "control_campaign_run",
    ("POST", "/campaigns/{campaign_id}/messages/{message_id}/ai-assist"): "control_campaign_run",
    ("POST", "/campaigns/{campaign_id}/messages/{message_id}/remove-lead"): "control_campaign_run",
    ("POST", "/campaigns/{campaign_id}/approve-changes"): "approve_campaign_changes",
    # T-253: pause governance. The review is readable like the monitor; submit is the rep or an
    # admin; only an admin rejects (approve-changes above approves).
    ("GET", "/campaigns/{campaign_id}/pause-review"): "view_outbox",
    ("POST", "/campaigns/{campaign_id}/pause-review/submit"): "control_campaign_run",
    ("POST", "/campaigns/{campaign_id}/reject-changes"): "approve_campaign_changes",
    # An admin finalizes their own pause edits in one step (T-368): admin only.
    (
        "POST",
        "/campaigns/{campaign_id}/pause-review/admin-finalize",
    ): "approve_campaign_changes",
    # Per-item decisions (T-367): admin only, like the whole-session ones above.
    (
        "POST",
        "/campaigns/{campaign_id}/pause-review/changes/{change_id}/approve",
    ): "approve_campaign_changes",
    (
        "POST",
        "/campaigns/{campaign_id}/pause-review/changes/{change_id}/reject",
    ): "approve_campaign_changes",
    # M5-A8: per-lead sending status (read-only for others) and the results CSV (D-087).
    ("GET", "/campaigns/{campaign_id}/sending-status"): "view_outbox",
    ("GET", "/campaigns/{campaign_id}/results.csv"): "export_csv",
    # M5-A6: the Outbox. Every role may view; a rep is limited to own campaigns in the service.
    ("GET", "/outbox"): "view_outbox",
    ("GET", "/outbox/{message_id}"): "view_outbox",
    # T-527: the saved draft rendered as the recipient will see it (same permission as the review).
    ("GET", "/sequences/{sequence_id}/emails/{step}/preview"): "view_campaigns",
    # M5-A10: the dashboard and the bell. Every role may use them; figures are scoped by role
    # and alerts by owner in the service (decision 6).
    ("GET", "/notifications/dashboard"): "view_dashboard",
    ("GET", "/notifications"): "view_dashboard",
    ("POST", "/notifications/read-all"): "view_dashboard",
    ("POST", "/notifications/{notification_id}/read"): "view_dashboard",
    # T-205: whether real sending is on. Every signed-in role may read this one boolean.
    ("GET", "/compliance/sending-mode"): "view_own_profile",
}
