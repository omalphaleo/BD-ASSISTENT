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
  dashboardSubtitle,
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
  // Reply-handling figures that B4's backend added (M6); used by the reply tiles (M6-B7).
  replies_awaiting_handling: 0,
  unclear_replies: 0,
  missed_reply_follow_ups: 0,
  replies: [
    { category: "interested", count: 0 },
    { category: "not_now", count: 3 },
  ],
  ...overrides,
});

describe("buildTiles", () => {
  it("lists the eight figures in reading order, the three reply tiles last (M6-B7)", () => {
    const tiles = buildTiles(
      figures({ replies_awaiting_handling: 7, unclear_replies: 2, missed_reply_follow_ups: 1 }),
    );
    expect(tiles.map((tile) => [tile.key, tile.value])).toEqual([
      ["sent_today", 4],
      ["sent_last_7_days", 20],
      ["leads_awaiting_review", 5],
      ["failed_sends", 2],
      ["follow_ups_past_due", 0],
      ["replies_awaiting_handling", 7],
      ["unclear_replies", 2],
      ["missed_reply_follow_ups", 1],
    ]);
  });

  it("links the reply tiles to the matching Replies views", () => {
    const byKey = Object.fromEntries(buildTiles(figures()).map((tile) => [tile.key, tile]));
    expect(byKey.replies_awaiting_handling.href).toBe("/replies?status=open");
    expect(byKey.unclear_replies.href).toBe("/replies?needs_label=1");
    expect(byKey.missed_reply_follow_ups.href).toBe("/replies?status=open");
  });

  it("links failed sends to the failed Outbox and review to the review queue", () => {
    const byKey = Object.fromEntries(buildTiles(figures()).map((tile) => [tile.key, tile]));
    expect(byKey.failed_sends.href).toBe("/outbox?status=failed");
    expect(byKey.leads_awaiting_review.href).toBe("/review");
  });

  it("uses the short labels and one-line descriptions of the brief", () => {
    const tiles = buildTiles(figures());
    expect(tiles.map((tile) => [tile.label, tile.hint])).toEqual([
      ["Sent today", "Since midnight"],
      ["Sent in last 7 days", "Including today"],
      ["Leads to review", "1 needs individual review"],
      ["Failed sends", "No retries left"],
      ["Overdue follow-ups", "Past their planned date"],
      ["Replies to handle", "Answer in Outlook, then mark handled"],
      ["Unclear replies", "Need a label from you"],
      ["Replies overdue", "Past the same-business-day follow-up"],
    ]);
  });

  it("adds warning badges only while a count is above zero", () => {
    const badges = (data: DashboardResponse) =>
      buildTiles(data).map((tile) => [tile.key, tile.badge, tile.badgeIcon ?? false]);
    expect(badges(figures({ follow_ups_past_due: 2 }))).toEqual([
      ["sent_today", undefined, false],
      ["sent_last_7_days", undefined, false],
      ["leads_awaiting_review", "Needs review", false],
      ["failed_sends", "Needs attention", true],
      ["follow_ups_past_due", "Overdue", true],
      ["replies_awaiting_handling", undefined, false],
      ["unclear_replies", undefined, false],
      ["missed_reply_follow_ups", undefined, false],
    ]);
    expect(
      badges(figures({ replies_awaiting_handling: 1, unclear_replies: 1, missed_reply_follow_ups: 1 })).slice(
        5,
      ),
    ).toEqual([
      ["replies_awaiting_handling", "Needs attention", false],
      ["unclear_replies", "Needs a label", false],
      ["missed_reply_follow_ups", "Overdue", true],
    ]);
    expect(
      buildTiles(figures({ failed_sends: 0, leads_awaiting_review: 0 })).every((tile) => !tile.badge),
    ).toBe(true);
  });

  it("flags figures that ask for action only while they are above zero", () => {
    const flagged = (data: DashboardResponse) =>
      buildTiles(data)
        .filter((tile) => tile.attention)
        .map((tile) => tile.key);
    expect(flagged(figures())).toEqual(["leads_awaiting_review", "failed_sends"]);
    expect(flagged(figures({ unclear_replies: 3 }))).toContain("unclear_replies");
    expect(
      flagged(figures({ failed_sends: 0, leads_awaiting_review: 0, follow_ups_past_due: 0 })),
    ).toEqual([]);
  });
});

describe("labels and totals", () => {
  it("words the subtitle for the scope", () => {
    expect(dashboardSubtitle("own")).toBe("Your activity across your campaigns");
    expect(dashboardSubtitle("team")).toBe("Team activity across all campaigns");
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
