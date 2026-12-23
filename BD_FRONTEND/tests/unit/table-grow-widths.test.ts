/**
 * Tests how a pixel-width table shares spare width between its columns (T-674).
 *
 * Needed because the Leads table must fill its card without widening the checkbox and action
 * columns, which would also move the pinned columns.
 */
import { describe, expect, it } from "vitest";

import { growWidths } from "@/components/ui/DataTable";

const WIDTHS = [50, 100, 300, 40];
const GROW = [false, true, true, false];

describe("growWidths", () => {
  it("shares the spare width among the growing columns only, using every pixel", () => {
    expect(growWidths(WIDTHS, GROW, 890)).toEqual([50, 200, 600, 40]);
    expect(growWidths(WIDTHS, GROW, 491)).toEqual([50, 100, 301, 40]);
  });

  it("keeps the given widths when the box is too narrow or nothing grows", () => {
    expect(growWidths(WIDTHS, GROW, 300)).toEqual(WIDTHS);
    expect(growWidths(WIDTHS, [false, false, false, false], 900)).toEqual(WIDTHS);
  });
});
