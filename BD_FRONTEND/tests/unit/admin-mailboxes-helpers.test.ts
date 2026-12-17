/**
 * Unit tests for the approvals helpers (task M7-B6).
 *
 * Needed so the status wording, the button rules and the error sentences cannot change unnoticed;
 * they are pure functions, so no component or network is involved.
 */
import { describe, expect, it } from "vitest";

import {
  DEFAULT_FILTER,
  FILTERS,
  MAX_NOTE_LENGTH,
  canDecide,
  canRevoke,
  describeApprovalFailure,
  isStaleFailure,
  statusLabel,
  statusTone,
} from "@/lib/admin/mailboxes";

describe("approvals helpers", () => {
  it("opens on Pending and lists four filters in order", () => {
    expect(DEFAULT_FILTER).toBe("pending_approval");
    expect(FILTERS.map((filter) => filter.label)).toEqual([
      "Pending",
      "Approved",
      "Rejected",
      "Revoked",
    ]);
  });

  it("labels and colours every status", () => {
    expect(statusLabel("pending_approval")).toBe("Waiting for approval");
    expect(statusLabel("not_connected")).toBe("Not connected");
    expect(statusTone("approved")).toBe("success");
    expect(statusTone("rejected")).toBe("danger");
    expect(statusTone("pending_approval")).toBe("warning");
  });

  it("offers Approve and Reject only when pending, Revoke only when approved", () => {
    expect(canDecide("pending_approval")).toBe(true);
    expect(canDecide("approved")).toBe(false);
    expect(canRevoke("approved")).toBe(true);
    expect(canRevoke("pending_approval")).toBe(false);
    expect(canRevoke("revoked")).toBe(false);
  });

  it("mirrors the server's note limit", () => {
    expect(MAX_NOTE_LENGTH).toBe(500);
  });

  it("maps each approval code to a fixed sentence", () => {
    expect(describeApprovalFailure(409, { code: "invalid_transition" })).toContain("already decided");
    expect(describeApprovalFailure(409, { code: "mailbox_inactive" })).toContain("deactivated");
    expect(describeApprovalFailure(409, { code: "owner_inactive" })).toContain("owner");
    expect(describeApprovalFailure(422, { code: "note_invalid" })).toContain("1 to 500");
    expect(describeApprovalFailure(404, { code: "mailbox_not_found" })).toContain("no longer exists");
  });

  it("falls back to the shared admin text for 403, no answer and unknown codes", () => {
    expect(describeApprovalFailure(403, undefined)).toBe("You are not allowed to do this.");
    expect(describeApprovalFailure(undefined, undefined)).toContain("Cannot reach the server");
    expect(describeApprovalFailure(500, { code: "surprise" })).toContain("Something went wrong");
  });

  it("treats only invalid_transition and mailbox_not_found as a stale list", () => {
    expect(isStaleFailure({ code: "invalid_transition" })).toBe(true);
    expect(isStaleFailure({ code: "mailbox_not_found" })).toBe(true);
    expect(isStaleFailure({ code: "note_invalid" })).toBe(false);
    expect(isStaleFailure(undefined)).toBe(false);
  });
});
