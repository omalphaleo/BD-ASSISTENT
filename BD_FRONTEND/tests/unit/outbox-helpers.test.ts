/**
 * Unit tests of the Outbox display helpers and the address-bar filters (task M5-A8).
 *
 * Needed so the status, step and defer-reason wording, the date format, the filters kept in the
 * URL and the failure texts cannot regress unnoticed. Pure functions only; no request is sent.
 */
import { describe, expect, it } from "vitest";

import {
  deferLabel,
  describeOutboxFailure,
  filtersFromParams,
  formatWhen,
  queryString,
  statusLabel,
  stepLabel,
} from "@/lib/outbox/outbox";

describe("labels", () => {
  it("names the statuses, steps and defer reasons, and falls back to the raw value", () => {
    expect(statusLabel("held")).toBe("Paused");
    expect(statusLabel("planned")).toBe("Queued");
    expect(statusLabel("mystery")).toBe("mystery");
    expect(stepLabel("follow_up_2")).toBe("Follow-up 2");
    expect(deferLabel("daily_cap")).toBe("Mailbox daily limit");
    expect(deferLabel("mailbox_not_approved")).toBe(
      "Waiting for mailbox approval",
    );
    expect(deferLabel("new_reason")).toBe("new_reason");
  });
});

describe("formatWhen", () => {
  it("shows an IST date and time, and a dash for a missing or invalid value", () => {
    expect(formatWhen("2031-03-05T09:04:59Z")).toBe("5 Mar 2031, 2:34 PM IST");
    expect(formatWhen(null)).toBe("—");
    expect(formatWhen("not a date")).toBe("—");
  });
});

describe("filters in the address bar", () => {
  it("reads known filters and drops unknown or malformed ones", () => {
    const filters = filtersFromParams({
      campaign: "c1",
      status: "deferred",
      step: "bogus",
      date_from: "2031-03-05",
      date_to: "5 March",
      page: "2",
    });
    expect(filters).toEqual({
      campaign: "c1",
      status: "deferred",
      step: undefined,
      dateFrom: "2031-03-05",
      dateTo: undefined,
      page: 2,
    });
  });

  it("treats a bad page as the first page", () => {
    expect(filtersFromParams({ page: "-3" }).page).toBe(0);
    expect(filtersFromParams({ page: "abc" }).page).toBe(0);
  });

  it("round-trips through the query string and leaves it empty when nothing is set", () => {
    const filters = { campaign: "c1", status: "sent", page: 1 } as const;
    const query = queryString(filters);
    expect(query).toBe("?campaign=c1&status=sent&page=1");
    const params = Object.fromEntries(new URLSearchParams(query));
    expect(filtersFromParams(params)).toMatchObject(filters);
    expect(queryString({ page: 0 })).toBe("");
  });
});

describe("describeOutboxFailure", () => {
  it("gives a fixed sentence per case", () => {
    expect(describeOutboxFailure(undefined)).toMatch(/cannot reach/i);
    expect(describeOutboxFailure(403)).toMatch(/not allowed/i);
    expect(describeOutboxFailure(404)).toMatch(/not found/i);
    expect(describeOutboxFailure(409)).toMatch(/not been sent yet/i);
    expect(describeOutboxFailure(500)).toMatch(/something went wrong/i);
  });
});
