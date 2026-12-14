/**
 * Tests for the inline highlight helpers of the Draft Review screen (T-343).
 *
 * Needed because the rules for which flagged text is drawn, how overlaps resolve and when an edit
 * clears a highlight live in pure functions; they are checked here without a browser.
 */
import { describe, expect, it } from "vitest";

import type { CheckResultResponse } from "@/lib/api/types.gen";
import {
  checkNumber,
  highlightTip,
  isSpanCurrent,
  segmentsByOffsets,
  segmentsBySearch,
} from "@/lib/review/highlights";
import { summarizeChecks } from "@/lib/review/review";

const BODY = "Hi Sam,\n\nWe cut {fjkanda} costs by 45% - WOW!";

const CHECKS: CheckResultResponse[] = [
  {
    check: "no_placeholders",
    status: "failed",
    message: "Leftover placeholder: {fjkanda}",
    spans: [
      {
        field: "body",
        start: 16,
        end: 25,
        matched_text: "{fjkanda}",
        severity: "hard_block",
      },
    ],
  },
  {
    check: "formatting",
    status: "warning",
    message: "All-caps word: WOW",
    spans: [
      {
        field: "body",
        // "WOW" sits at 41..44 in BODY (the character at 40 is a space).
        start: 41,
        end: 44,
        matched_text: "WOW",
        severity: "warning",
      },
    ],
  },
];

describe("segmentsByOffsets", () => {
  it("marks each flagged range with its check and severity and keeps the other text plain", () => {
    const segments = segmentsByOffsets(BODY, "body", CHECKS);
    const marked = segments.filter((s) => s.highlight);
    expect(marked.map((s) => s.text)).toEqual(["{fjkanda}", "WOW"]);
    expect(marked[0].highlight?.severity).toBe("hard_block");
    expect(marked[1].highlight?.severity).toBe("warning");
    expect(segments.map((s) => s.text).join("")).toBe(BODY);
  });

  it("skips a span whose offsets no longer match the text instead of drawing it wrongly", () => {
    const segments = segmentsByOffsets(
      "Different text entirely, long enough to hold offsets....",
      "body",
      CHECKS,
    );
    expect(segments.every((s) => !s.highlight)).toBe(true);
  });

  it("ignores spans of the other field", () => {
    expect(
      segmentsByOffsets(BODY, "subject", CHECKS).every((s) => !s.highlight),
    ).toBe(true);
  });

  it("keeps the hard block when a warning overlaps it", () => {
    const overlapping: CheckResultResponse[] = [
      CHECKS[0],
      {
        check: "formatting",
        status: "warning",
        message: "",
        spans: [
          {
            field: "body",
            start: 18,
            end: 22,
            matched_text: "kand",
            severity: "warning",
          },
        ],
      },
    ];
    const marked = segmentsByOffsets(BODY, "body", overlapping).filter(
      (s) => s.highlight,
    );
    expect(marked.map((s) => s.text)).toEqual(["{fjkanda}"]);
  });

  it("clears a span once the rep has edited the flagged text away", () => {
    const texts = {
      saved: ["We cut {fjkanda} costs"],
      editing: ["We cut costs"],
    };
    const marked = segmentsByOffsets(BODY, "body", CHECKS, texts).filter(
      (s) => s.highlight,
    );
    // The placeholder was editable and is gone; "WOW" was in no editable text, so it stays.
    expect(marked.map((s) => s.text)).toEqual(["WOW"]);
  });
});

describe("isSpanCurrent", () => {
  it("is always true in the saved view", () => {
    expect(isSpanCurrent(CHECKS[0].spans![0], undefined)).toBe(true);
  });
});

describe("segmentsBySearch", () => {
  it("marks every occurrence of the flagged text in an editor box and follows edits", () => {
    const before = segmentsBySearch("{fjkanda} and {fjkanda}", "body", CHECKS);
    expect(before.filter((s) => s.highlight)).toHaveLength(2);
    const after = segmentsBySearch("fixed and fixed", "body", CHECKS);
    expect(after.filter((s) => s.highlight)).toHaveLength(0);
  });
});

describe("tooltip text", () => {
  it("names the check number, its label and whether it blocks approval", () => {
    expect(checkNumber("no_placeholders")).toBe(3);
    expect(highlightTip("no_placeholders", "hard_block")).toBe(
      "Check #3: No leftover placeholders · Blocks approval",
    );
    expect(highlightTip("formatting", "warning")).toBe(
      "Check #8: Style · Warning",
    );
  });
});

describe("ignored checks (T-347)", () => {
  it("draws no highlight for an ignored check and counts it as ignored", () => {
    // Ignoring the placeholder check removes its inline highlight at once.
    const ignored: CheckResultResponse[] = CHECKS.map((c) =>
      c.check === "no_placeholders" ? { ...c, ignored: true } : c,
    );
    const marked = segmentsByOffsets(BODY, "body", ignored, undefined)
      .filter((s) => s.highlight)
      .map((s) => s.highlight?.check);
    expect(marked).not.toContain("no_placeholders");
    expect(marked).toContain("formatting");
    expect(summarizeChecks(ignored)).toContain("1 ignored");
    expect(summarizeChecks(ignored)).not.toContain("failed");
  });
});
