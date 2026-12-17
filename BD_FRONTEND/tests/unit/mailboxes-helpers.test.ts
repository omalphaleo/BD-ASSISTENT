/**
 * Tests for the own-Mailboxes display helpers (task M7-B5).
 *
 * Needed so every status label and tone, the connect and disconnect choices, the return-reason
 * messages and the authorize-URL check cannot change unnoticed. The helpers are pure functions
 * over server values; all mailboxes here are synthetic.
 */
import { describe, expect, it } from "vitest";

import type { OwnConnectionResponse } from "@/lib/mailboxes/api";
import {
  canConnect,
  canDisconnect,
  canMakePrimary,
  decisionNote,
  describeConnectFailure,
  describeMailboxFailure,
  describeReturnReason,
  disconnectWarning,
  isSafeAuthorizeUrl,
  statusLabel,
  statusTone,
} from "@/lib/mailboxes/mailboxes";

const row = (overrides: Partial<OwnConnectionResponse>): OwnConnectionResponse => ({
  mailbox_id: "m1",
  address: "rep@example.test",
  display_name: null,
  is_active: true,
  connection_status: "not_connected",
  connected_at: null,
  status_note: null,
  needs_reconnect: false,
  is_primary: false,
  ...overrides,
});

describe("status labels and tones", () => {
  it("each server status has the approved label and tone", () => {
    expect(statusLabel("not_connected")).toBe("Not connected");
    expect(statusLabel("pending_approval")).toBe("Pending Approval");
    expect(statusLabel("approved")).toBe("Approved");
    expect(statusLabel("rejected")).toBe("Rejected");
    expect(statusLabel("revoked")).toBe("Revoked");
    expect(statusTone("not_connected")).toBe("neutral");
    expect(statusTone("pending_approval")).toBe("warning");
    expect(statusTone("approved")).toBe("success");
    expect(statusTone("rejected")).toBe("danger");
    expect(statusTone("revoked")).toBe("danger");
  });
});

describe("make primary", () => {
  it("is offered for a connected, active, non-primary mailbox when the user has more than one", () => {
    expect(canMakePrimary(row({ connection_status: "approved" }), 2)).toBe(true);
    expect(canMakePrimary(row({ connection_status: "pending_approval" }), 2)).toBe(true);
  });

  it("is hidden for the primary one, a single mailbox, an unconnected or switched-off one", () => {
    expect(canMakePrimary(row({ connection_status: "approved", is_primary: true }), 2)).toBe(false);
    expect(canMakePrimary(row({ connection_status: "approved" }), 1)).toBe(false);
    expect(canMakePrimary(row({ connection_status: "revoked" }), 2)).toBe(false);
    expect(canMakePrimary(row({ connection_status: "approved", is_active: false }), 2)).toBe(false);
  });
});

describe("buttons", () => {
  it("connect is offered when not connected, rejected, revoked, or needs reconnect", () => {
    expect(canConnect(row({ connection_status: "not_connected" }))).toBe(true);
    expect(canConnect(row({ connection_status: "rejected" }))).toBe(true);
    expect(canConnect(row({ connection_status: "revoked" }))).toBe(true);
    expect(canConnect(row({ connection_status: "approved", needs_reconnect: true }))).toBe(true);
    expect(canConnect(row({ connection_status: "pending_approval", needs_reconnect: true }))).toBe(true);
  });

  it("connect is hidden for a healthy pending or approved mailbox", () => {
    expect(canConnect(row({ connection_status: "approved" }))).toBe(false);
    expect(canConnect(row({ connection_status: "pending_approval" }))).toBe(false);
  });

  it("disconnect is offered for everything except not connected", () => {
    expect(canDisconnect(row({ connection_status: "not_connected" }))).toBe(false);
    for (const status of ["pending_approval", "approved", "rejected", "revoked"] as const) {
      expect(canDisconnect(row({ connection_status: status }))).toBe(true);
    }
  });
});

describe("decisionNote", () => {
  it("shows the note only for a rejected or revoked mailbox", () => {
    expect(decisionNote(row({ connection_status: "rejected", status_note: "Wrong address" }))).toBe("Wrong address");
    expect(decisionNote(row({ connection_status: "revoked", status_note: "Left the team" }))).toBe("Left the team");
    expect(decisionNote(row({ connection_status: "approved", status_note: "ok" }))).toBeNull();
    expect(decisionNote(row({ connection_status: "rejected", status_note: null }))).toBeNull();
  });
});

describe("disconnectWarning", () => {
  it("rep with an approved mailbox: held emails and re-approval", () => {
    const text = disconnectWarning(row({ connection_status: "approved" }), "rep");
    expect(text).toContain("held");
    expect(text).toContain("approve the mailbox again");
  });

  it("admin with an approved mailbox: held emails, no re-approval sentence", () => {
    const text = disconnectWarning(row({ connection_status: "approved" }), "admin");
    expect(text).toContain("held");
    expect(text).not.toContain("approve the mailbox again");
  });

  it("rejected mailbox for an admin: only the plain removal sentence", () => {
    expect(disconnectWarning(row({ connection_status: "rejected" }), "admin")).toBe(
      "The Microsoft connection of this mailbox will be removed.",
    );
  });
});

describe("messages", () => {
  it("known return reasons get their own text", () => {
    expect(describeReturnReason("consent_denied")).toContain("cancelled");
    expect(describeReturnReason("account_in_use")).toContain("already linked");
    expect(describeReturnReason("microsoft_unavailable")).toContain("not responding");
  });

  it("an unknown or prototype-like reason gets the generic text and is never echoed", () => {
    const generic = describeReturnReason("something_new");
    expect(generic).toBe("Could not connect the mailbox. Please try again.");
    expect(generic).not.toContain("something_new");
    expect(describeReturnReason("constructor")).toBe(generic);
  });

  it("connect failures: 409 mock mode, 503 no key, anything else generic", () => {
    expect(describeConnectFailure(409)).toBe("Microsoft mail is not enabled in this environment.");
    expect(describeConnectFailure(503)).toContain("unavailable");
    expect(describeConnectFailure(500)).toContain("Could not connect");
    expect(describeConnectFailure(undefined)).toContain("Could not connect");
  });

  it("list and disconnect failures by status", () => {
    expect(describeMailboxFailure(404)).toContain("no longer exists");
    expect(describeMailboxFailure(403)).toContain("permission");
    expect(describeMailboxFailure(500)).toContain("Something went wrong");
  });
});

describe("isSafeAuthorizeUrl", () => {
  it("accepts an https URL only", () => {
    expect(isSafeAuthorizeUrl("https://login.microsoftonline.com/x/authorize?a=1")).toBe(true);
    expect(isSafeAuthorizeUrl("http://login.example.test/")).toBe(false);
    expect(isSafeAuthorizeUrl("javascript:alert(1)")).toBe(false);
    expect(isSafeAuthorizeUrl("not a url")).toBe(false);
    expect(isSafeAuthorizeUrl(undefined)).toBe(false);
    expect(isSafeAuthorizeUrl(42)).toBe(false);
  });
});
