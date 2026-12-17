/**
 * Unit tests for the campaign wizard's no-mailbox hint (M7-B7).
 *
 * Needed so the choice of wording when several mailboxes are unselectable (pending first, then
 * rejected, then revoked, else generic) cannot change unnoticed. Pure function, synthetic data.
 */
import { describe, expect, it } from "vitest";

import { MAILBOXES_PATH, mailboxHint } from "@/lib/campaigns/mailbox-hint";

type Status = Parameters<typeof mailboxHint>[0][number]["connection_status"];
const rows = (...statuses: Status[]) => statuses.map((connection_status) => ({ connection_status }));

describe("mailboxHint", () => {
  it("pending wins over rejected and revoked", () => {
    expect(mailboxHint(rows("revoked", "rejected", "pending_approval")).message).toMatch(/waiting for admin approval/);
  });

  it("rejected wins over revoked", () => {
    expect(mailboxHint(rows("revoked", "rejected")).message).toMatch(/rejected/);
  });

  it("revoked alone is named", () => {
    expect(mailboxHint(rows("revoked")).message).toMatch(/revoked/);
  });

  it("no mailbox or only unconnected ones gives the generic hint", () => {
    expect(mailboxHint([]).message).toMatch(/no mailbox approved/);
    expect(mailboxHint(rows("not_connected")).message).toMatch(/no mailbox approved/);
  });

  it("always links to the My mailboxes screen", () => {
    expect(mailboxHint([]).href).toBe(MAILBOXES_PATH);
    expect(MAILBOXES_PATH).toBe("/mailboxes");
  });
});
