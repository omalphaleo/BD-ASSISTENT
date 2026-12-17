/**
 * Unit tests for the Review list's row, card, sort and paging helpers (T-535).
 *
 * Needed so the campaign rows (counts that ignore the status card, status and date from the
 * campaign list), the six status cards, the sort options, page slicing and the validation summary
 * of the expanded row cannot regress unnoticed. Pure functions with synthetic rows; no request is
 * sent.
 */
import { describe, expect, it } from "vitest";

import { summarizeValidation } from "@/components/review/ReviewRowDetails";
import type { EmailDetail, SequenceSummary } from "@/lib/review/api";
import {
  buildCampaignRows,
  pageOfRows,
  parseSort,
  rowMetaLine,
  sequenceCountLabel,
  sortCampaignRows,
  STATUS_CARDS,
  type CampaignInfo,
} from "@/lib/review/campaign-rows";

function summary(overrides: Partial<SequenceSummary> = {}): SequenceSummary {
  return {
    id: "s1",
    campaign_id: "c1",
    campaign_name: "Alpha",
    status: "ready",
    lead_name: "Ada",
    lead_id: "p1",
    lead_title: null,
    company_name: "Acme",
    warning_count: 0,
    failure_count: 0,
    approval_state: "not_requested",
    owner_id: "u1",
    updated_at: "2026-11-01T10:00:00Z",
    ...overrides,
  };
}

const INFO: ReadonlyMap<string, CampaignInfo> = new Map([
  ["c1", { id: "c1", status: "awaiting_review", createdAt: "2026-10-01T00:00:00Z" }],
]);

describe("STATUS_CARDS", () => {
  it("are the six cards in the agreed order, with Generating left out", () => {
    expect(STATUS_CARDS.map((card) => card.label)).toEqual([
      "All campaigns",
      "Needs attention",
      "Ready",
      "Waiting for approval",
      "Approved",
      "Cancelled",
    ]);
    expect(STATUS_CARDS.map((card) => card.id)).not.toContain("generating");
  });
});

describe("buildCampaignRows", () => {
  const all = [
    summary({ id: "s1" }),
    summary({ id: "s2", status: "approved", updated_at: "2026-11-05T10:00:00Z" }),
    summary({ id: "s3", campaign_id: "c2", campaign_name: "Beta", status: "ready" }),
  ];

  it("counts all of a campaign's sequences even when a status card hides some", () => {
    const visible = all.filter((item) => item.status === "approved");
    const rows = buildCampaignRows(visible, all, INFO, ["ready"]);

    expect(rows).toHaveLength(1);
    expect(rows[0].totalSequences).toBe(2);
    expect(rows[0].sequences.map((item) => item.id)).toEqual(["s2"]);
  });

  it("takes status and creation date from the campaign list, and leaves them null when unknown", () => {
    const rows = buildCampaignRows(all, all, INFO, ["ready"]);
    const alpha = rows.find((row) => row.campaignId === "c1");
    const beta = rows.find((row) => row.campaignId === "c2");

    expect(alpha?.status).toBe("awaiting_review");
    expect(alpha?.createdAt).toBe("2026-10-01T00:00:00Z");
    expect(beta?.status).toBeNull();
    expect(beta?.createdAt).toBeNull();
  });

  it("keeps a campaign's sequences in review order and its newest change", () => {
    const rows = buildCampaignRows(all, all, INFO, ["ready"]);
    const alpha = rows.find((row) => row.campaignId === "c1");

    expect(alpha?.sequences.map((item) => item.id)).toEqual(["s1", "s2"]); // ready before approved
    expect(alpha?.latestUpdate).toBe("2026-11-05T10:00:00Z");
  });
});

describe("sortCampaignRows", () => {
  const all = [
    summary({ id: "a1", campaign_id: "a", campaign_name: "Alpha", updated_at: "2026-11-01T00:00:00Z" }),
    summary({ id: "a2", campaign_id: "a", campaign_name: "Alpha", updated_at: "2026-11-01T00:00:00Z" }),
    summary({ id: "b1", campaign_id: "b", campaign_name: "Beta", updated_at: "2026-12-01T00:00:00Z" }),
    summary({ id: "c1", campaign_id: "c", campaign_name: "Cargo", status: "approved", updated_at: "2026-10-01T00:00:00Z" }),
  ];
  const rows = buildCampaignRows(all, all, new Map(), ["ready"]);
  const names = (sort: Parameters<typeof sortCampaignRows>[1]) =>
    sortCampaignRows(rows, sort).map((row) => row.campaignName);

  it("sorts by the newest change, by name, by size, and by what waits for the person", () => {
    expect(names("recent")).toEqual(["Beta", "Alpha", "Cargo"]);
    expect(names("name")).toEqual(["Alpha", "Beta", "Cargo"]);
    expect(names("size")).toEqual(["Alpha", "Beta", "Cargo"]);
    expect(names("action")).toEqual(["Alpha", "Beta", "Cargo"]);
  });

  it("does not change the rows it was given", () => {
    const before = rows.map((row) => row.campaignName);
    sortCampaignRows(rows, "name");
    expect(rows.map((row) => row.campaignName)).toEqual(before);
  });
});

describe("parseSort", () => {
  it("keeps a known sort and falls back to Recent for anything else", () => {
    expect(parseSort("name")).toBe("name");
    expect(parseSort("nonsense")).toBe("recent");
    expect(parseSort(undefined)).toBe("recent");
  });
});

describe("pageOfRows", () => {
  const items = Array.from({ length: 25 }, (_, index) => index + 1);

  it("slices a page and clamps a page past the end", () => {
    expect(pageOfRows(items, 1, 10)).toHaveLength(10);
    expect(pageOfRows(items, 3, 10)).toEqual([21, 22, 23, 24, 25]);
    expect(pageOfRows(items, 9, 10)).toEqual([21, 22, 23, 24, 25]);
    expect(pageOfRows(items, 0, 10)[0]).toBe(1);
    expect(pageOfRows([], 1, 10)).toEqual([]);
  });
});

describe("row text", () => {
  it("counts sequences in the singular and plural and adds the date only when known", () => {
    const formatDate = (value: string) => `on:${value}`;

    expect(sequenceCountLabel(1)).toBe("1 sequence");
    expect(sequenceCountLabel(3)).toBe("3 sequences");
    expect(rowMetaLine({ totalSequences: 3, createdAt: "2026-10-01" }, formatDate)).toBe(
      "3 sequences, Created on on:2026-10-01",
    );
    expect(rowMetaLine({ totalSequences: 1, createdAt: null }, formatDate)).toBe("1 sequence");
  });
});

describe("summarizeValidation", () => {
  const email = (step: number, checks: EmailDetail["checks"]): EmailDetail => ({
    step,
    subject: "Hi",
    body: "Body",
    ai_sections: {},
    has_history: false,
    validation_status: "passed",
    checks,
  });

  it("lists failed and warned checks with their email, counts passed and ignored ones", () => {
    const result = summarizeValidation([
      email(1, [
        { check: "length_limits", status: "failed", message: "Too long", ignored: false },
        { check: "formatting", status: "passed", message: "ok", ignored: false },
      ]),
      email(2, [
        { check: "no_placeholders", status: "warning", message: "Maybe", ignored: false },
        { check: "lead_identity", status: "failed", message: "Known", ignored: true },
        { check: "formatting", status: "passed", message: "ok", ignored: false },
      ]),
    ]);

    expect(result.total).toBe(5);
    expect(result.passed).toBe(2);
    expect(result.ignored).toBe(1);
    expect(result.issues.map((issue) => [issue.status, issue.label])).toEqual([
      ["failed", "Email 1: Length limits"],
      ["warning", "Email 2: No leftover placeholders"],
    ]);
  });

  it("is empty when no check has run", () => {
    expect(summarizeValidation([email(1, [])])).toEqual({ issues: [], passed: 0, ignored: 0, total: 0 });
  });
});
