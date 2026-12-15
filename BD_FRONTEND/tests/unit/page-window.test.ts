/**
 * Tests of `pageWindow`, the page-number list of the numbered pager.
 *
 * Needed so the Leads footer shows 1 … 4 5 6 … last (first, last, the current page and one
 * neighbour, with a gap where pages are skipped) and never a number outside the real range.
 */
import { describe, expect, it } from "vitest";

import { pageWindow } from "@/components/ui/DataTable";

describe("pageWindow", () => {
  it("a few pages are all listed, with no gap", () => {
    expect(pageWindow(1, 3)).toEqual([1, 2, 3]);
  });

  it("a middle page keeps first, last and its neighbours, with a gap on each side", () => {
    expect(pageWindow(10, 20)).toEqual([1, null, 9, 10, 11, null, 20]);
  });

  it("near the start there is only a gap before the last page", () => {
    expect(pageWindow(1, 20)).toEqual([1, 2, null, 20]);
  });

  it("one page is just 1", () => {
    expect(pageWindow(1, 1)).toEqual([1]);
  });
});
