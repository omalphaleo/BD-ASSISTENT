/**
 * Unit tests for the dashboard display helpers (task M5-A10).
 *
 * Needed so the tile wording and links, the reply category names, the bell's badge text and the
 * failure messages cannot change unnoticed. Pure functions only; every figure below is synthetic.
 */
import { describe, expect, it } from "vitest";

import type { DashboardResponse } from "@/lib/dashboard/api";
import {
  badgeText,
  bellLabel,
  buildTiles,
  dashboardTitle,
  describeDashboardFailure,
  replyLabel,
  totalReplies,
} from "@/lib/dashboard/dashboard";

const figures = (overrides: Partial<DashboardResponse> = {}): DashboardResponse => ({
  scope: "own",
  as_of: "2031-03-05T09:00:00Z",
  sent_today: 4,
  sent_last_7_days: 20,
  failed_sends: 2,
  leads_awaiting_review: 5,
  leads_needing_attention: 1,
  follow_ups_past_due: 0,
  replies: [
    { category: "interested", count: 0 },
    { category: "not_now", count: 3 },
  ],
  ...overrides,
});

describe("buildTiles", () => {
  it("lists the five figures in reading order with their values", () => {
    const tiles = buildTiles(figures());
    expect(tiles.map((tile) => [tile.key, tile.value])).toEqual([
      ["sent_today", 4],
      ["sent_last_7_days", 20],
      ["leads_awaiting_review", 5],
      ["failed_sends", 2],
      ["follow_ups_past_due", 0],
    ]);
  });

  it("links failed sends to the failed Outbox and review to the review queue", () => {
    const byKey = Object.fromEntries(buildTiles(figures()).map((tile) => [tile.key, tile]));
    expect(byKey.failed_sends.href).toBe("/outbox?status=failed");
    expect(byKey.leads_awaiting_review.href).toBe("/review");
  });

  it("mentions how many reviews need attention", () => {
    const tile = buildTiles(figures()).find((item) => item.key === "leads_awaiting_review");
    expect(tile?.hint).toContain("1 of them need attention");
  });

  it("flags figures that ask for action only while they are above zero", () => {
    const flagged = (data: DashboardResponse) =>
      buildTiles(data)
        .filter((tile) => tile.attention)
        .map((tile) => tile.key);
    expect(flagged(figures())).toEqual(["leads_awaiting_review", "failed_sends"]);
    expect(
      flagged(figures({ failed_sends: 0, leads_awaiting_review: 0, follow_ups_past_due: 0 })),
    ).toEqual([]);
  });
});

describe("labels and totals", () => {
  it("names the scope", () => {
    expect(dashboardTitle("own")).toBe("Your activity");
    expect(dashboardTitle("team")).toBe("Team activity");
  });

  it("names reply categories and falls back to the raw value", () => {
    expect(replyLabel("out_of_office")).toBe("Out of office");
    expect(replyLabel("something_new")).toBe("something_new");
  });

  it("sums the replies", () => {
    expect(totalReplies(figures())).toBe(3);
    expect(totalReplies(figures({ replies: [] }))).toBe(0);
  });
});

describe("the bell", () => {
  it("adds the unread count to the accessible name", () => {
    expect(bellLabel(0)).toBe("Notifications");
    expect(bellLabel(3)).toBe("Notifications, 3 unread");
  });

  it("caps the badge at 99+", () => {
    expect(badgeText(7)).toBe("7");
    expect(badgeText(99)).toBe("99");
    expect(badgeText(100)).toBe("99+");
  });
});

describe("describeDashboardFailure", () => {
  it("uses fixed plain texts without server detail", () => {
    expect(describeDashboardFailure(undefined)).toMatch(/cannot reach the server/i);
    expect(describeDashboardFailure(403)).toMatch(/not allowed/i);
    expect(describeDashboardFailure(500)).toMatch(/something went wrong/i);
  });
});
