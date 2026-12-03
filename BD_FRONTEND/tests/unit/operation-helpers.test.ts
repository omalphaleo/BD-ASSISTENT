/**
 * Unit tests of the campaign operation helpers (task M5-A8).
 *
 * Needed so the sentences for refused Start, Pause and Resume calls, the skipped-lead summary,
 * the estimate warnings and the results download cannot regress unnoticed. The server's fixed
 * `code` chooses each sentence; no server text is shown raw. Pure functions; no request is sent.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  assumptionLabel,
  describeControlFailure,
  describeSkipped,
  saveResultsCsv,
  warningLabel,
} from "@/lib/campaigns/operation/helpers";

describe("describeControlFailure", () => {
  it("maps each server code to its own sentence", () => {
    expect(describeControlFailure(409, { code: "campaign_state" })).toMatch(
      /not in a state/i,
    );
    expect(describeControlFailure(409, { code: "no_mailbox" })).toMatch(
      /no active mailbox/i,
    );
    expect(describeControlFailure(409, { code: "ambiguous_mailbox" })).toMatch(
      /more than one mailbox/i,
    );
    expect(
      describeControlFailure(409, {
        code: "no_plannable_leads",
        skipped: { no_usable_email: 2 },
      }),
    ).toBe("No lead can be sent to. Skipped: 2 with no usable work email.");
  });

  it("handles no answer, 403, 404 and an unknown body without echoing server text", () => {
    expect(describeControlFailure(undefined, undefined)).toMatch(
      /cannot reach/i,
    );
    expect(describeControlFailure(403, { detail: "secret" })).toMatch(
      /owns this campaign/i,
    );
    expect(describeControlFailure(404, undefined)).toMatch(/not found/i);
    expect(
      describeControlFailure(500, { detail: "stack trace" }),
    ).not.toContain("stack trace");
  });
});

describe("describeSkipped", () => {
  it("lists only the reasons with a count, and is empty when none", () => {
    expect(
      describeSkipped({
        ineligible: 1,
        incomplete_sequence: 0,
        no_usable_email: 3,
      }),
    ).toBe(
      "Skipped: 1 with an eligibility block, 3 with no usable work email.",
    );
    expect(describeSkipped({})).toBe("");
    expect(describeSkipped(undefined)).toBe("");
  });
});

describe("estimate texts", () => {
  it("shows the D-029 flag and the assumptions, and falls back to the code", () => {
    expect(warningLabel("one_week_target_unreachable")).toMatch(
      /more than 7 calendar days/,
    );
    expect(warningLabel("target_not_met")).toMatch(/cannot be met/);
    expect(assumptionLabel("uses_default_time_zone")).toMatch(
      /default sending time zone/,
    );
    expect(warningLabel("unknown_code")).toBe("unknown_code");
  });
});

describe("saveResultsCsv", () => {
  afterEach(() => vi.restoreAllMocks());

  it("hands a blob to the browser under the server's file name and returns null", () => {
    const create = vi.fn(() => "blob:x");
    const revoke = vi.fn();
    vi.stubGlobal("URL", { createObjectURL: create, revokeObjectURL: revoke });
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});
    const response = new Response("a,b", {
      headers: {
        "content-disposition": 'attachment; filename="campaign-results-7.csv"',
      },
    });
    expect(saveResultsCsv({ data: new Blob(["a,b"]), response })).toBeNull();
    expect(click).toHaveBeenCalledOnce();
    expect(create).toHaveBeenCalledOnce();
    expect(revoke).toHaveBeenCalledWith("blob:x");
    vi.unstubAllGlobals();
  });

  it("returns a sentence when there is no file", () => {
    expect(
      saveResultsCsv({
        error: {},
        response: new Response(null, { status: 404 }),
      }),
    ).toMatch(/not allowed/i);
    expect(
      saveResultsCsv({
        error: { detail: "60000 recipients; one export holds at most 50000" },
        response: new Response(null, { status: 422 }),
      }),
    ).toMatch(/60000 recipients/);
    expect(saveResultsCsv({})).toMatch(/cannot reach/i);
  });
});
