/**
 * Unit tests for the Campaigns list helpers (T-536).
 *
 * Needed so the sort orders, page slicing, the Edit/View/Review action, the "..." menu items and
 * the status icons cannot regress unnoticed. Pure functions with synthetic campaigns; no request
 * is sent.
 */
import { describe, expect, it } from "vitest";

import type { CampaignResponse, CampaignStatus } from "@/lib/campaigns/api";
import {
  campaignStatusIcon,
  pageOfCampaigns,
  rowActionFor,
  rowMenuItems,
  sortCampaigns,
} from "@/lib/campaigns/campaign-list";

function campaign(overrides: Partial<CampaignResponse> = {}): CampaignResponse {
  return {
    id: "c1",
    name: "Alpha",
    status: "awaiting_review",
    owner: { id: "u1", email: "rep@example.com" },
    lead_count: 10,
    eligible_count: 8,
    excluded_count: 2,
    target_completion_date: null,
    created_at: "2026-11-01T00:00:00Z",
    updated_at: "2026-11-01T00:00:00Z",
    ...overrides,
  } as CampaignResponse;
}

describe("sortCampaigns", () => {
  const rows = [
    campaign({ id: "a", name: "Bravo", created_at: "2026-11-01T00:00:00Z", lead_count: 5 }),
    campaign({ id: "b", name: "Alpha", created_at: "2026-11-03T00:00:00Z", lead_count: 50, target_completion_date: "2026-12-20" }),
    campaign({ id: "c", name: "Charlie", created_at: "2026-11-02T00:00:00Z", lead_count: 20, target_completion_date: "2026-12-05" }),
  ];
  const ids = (sort: Parameters<typeof sortCampaigns>[1]) => sortCampaigns(rows, sort).map((row) => row.id);

  it("orders by newest, oldest, name, lead count and soonest target date (none last)", () => {
    expect(ids("recent")).toEqual(["b", "c", "a"]);
    expect(ids("oldest")).toEqual(["a", "c", "b"]);
    expect(ids("name")).toEqual(["b", "a", "c"]);
    expect(ids("leads")).toEqual(["b", "c", "a"]);
    expect(ids("target")).toEqual(["c", "b", "a"]);
  });

  it("does not change the list it was given", () => {
    const before = rows.map((row) => row.id);
    sortCampaigns(rows, "name");
    expect(rows.map((row) => row.id)).toEqual(before);
  });
});

describe("pageOfCampaigns", () => {
  const items = Array.from({ length: 40 }, (_, index) => index);

  it("slices 18 per page and clamps a page past the end", () => {
    expect(pageOfCampaigns(items, 1, 18)).toHaveLength(18);
    expect(pageOfCampaigns(items, 3, 18)).toEqual([36, 37, 38, 39]);
    expect(pageOfCampaigns(items, 9, 18)).toEqual([36, 37, 38, 39]);
    expect(pageOfCampaigns([], 1, 18)).toEqual([]);
  });
});

describe("rowActionFor", () => {
  it("is Edit for the owner's draft, View for another's draft and Review for every later status", () => {
    expect(rowActionFor(campaign({ status: "draft" }), true)).toEqual({ label: "Edit", href: "/campaigns/c1" });
    expect(rowActionFor(campaign({ status: "draft" }), false)).toEqual({ label: "View", href: "/campaigns/c1" });
    const laterStatuses: CampaignStatus[] = ["generating", "awaiting_review", "running", "cancelled"];
    for (const status of laterStatuses) {
      expect(rowActionFor(campaign({ status }), true)).toEqual({ label: "Review", href: "/review?campaign=c1" });
    }
  });
});

describe("rowMenuItems", () => {
  it("lists Open campaign always, Review emails after draft and the monitor for started campaigns", () => {
    const labels = (status: CampaignStatus) => rowMenuItems(campaign({ status })).map((item) => item.label);

    expect(labels("draft")).toEqual(["Open campaign"]);
    expect(labels("awaiting_review")).toEqual(["Open campaign", "Review emails"]);
    expect(labels("running")).toEqual(["Open campaign", "Review emails", "Open execution monitor"]);
    expect(labels("cancelled")).toEqual(["Open campaign", "Review emails"]);
  });
});

describe("campaignStatusIcon", () => {
  it("gives every known status an icon and unknown ones a neutral icon", () => {
    expect(campaignStatusIcon("draft")).toBe("draft");
    expect(campaignStatusIcon("running")).toBe("play");
    expect(campaignStatusIcon("cancelled")).toBe("rejected");
    expect(campaignStatusIcon("something_new")).toBe("all");
  });
});
