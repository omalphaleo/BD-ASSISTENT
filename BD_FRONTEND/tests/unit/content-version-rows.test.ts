/**
 * Tests for the version history rows (buildVersionRows) used by the history table.
 *
 * Needed so a version row shows only what that version changed, never a wall of dashes for empty
 * fields or the fixed identity fields (key, name, employee range). Pure functions; data is
 * synthetic.
 */
import { describe, expect, it } from "vitest";

import { buildVersionRows } from "@/lib/content/config";

const BASE = { key: "smb", name: "SMB", min_employees: 1, max_employees: 200 };

function version(number: number, snapshot: Record<string, unknown>) {
  return { version_number: number, created_at: "2026-12-01T06:08:00Z", snapshot };
}

describe("buildVersionRows", () => {
  it("lists only the fields that changed compared with the next older version", () => {
    const rows = buildVersionRows([
      version(2, { ...BASE, tone: "warm", avoid: "jargon" }),
      version(1, { ...BASE, tone: "warm", avoid: "" }),
    ]);

    expect(rows.map((row) => row.number)).toEqual([2, 1]);
    expect(rows[0].changes).toEqual([{ label: "avoid", value: "jargon" }]);
    // The oldest version lists every field that has a value.
    expect(rows[1].changes).toEqual([{ label: "tone", value: "warm" }]);
  });

  it("hides identity fields and empty values, so an all-empty version has no changes", () => {
    const rows = buildVersionRows([
      version(1, { ...BASE, tone: "", avoid: "", offerings: "", pain_points: "" }),
    ]);

    expect(rows[0].changes).toEqual([]);
  });

  it("shows a reset to blank as a version with no visible changes, not a wall of dashes", () => {
    const rows = buildVersionRows([
      version(2, { ...BASE, tone: "" }),
      version(1, { ...BASE, tone: "warm" }),
    ]);

    // Clearing a field is a change, but the new value is empty, so nothing is listed for it.
    expect(rows[0].changes).toEqual([]);
    expect(rows[1].changes).toEqual([{ label: "tone", value: "warm" }]);
  });

  it("compares lists by value (banned words)", () => {
    const rows = buildVersionRows([
      version(2, { tone: "x", banned_words: ["guarantee", "100%"] }),
      version(1, { tone: "x", banned_words: ["guarantee"] }),
    ]);

    expect(rows[0].changes).toEqual([{ label: "banned words", value: "guarantee; 100%" }]);
  });
});
