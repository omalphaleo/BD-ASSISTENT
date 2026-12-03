/**
 * Unit tests for shared IST date and timestamp formatters.
 *
 * Needed so UTC timestamps always convert accurately to Asia/Kolkata (+05:30), bare YYYY-MM-DD
 * calendar dates are preserved without timezone shifting, and missing/invalid inputs return "—".
 */
import { describe, expect, it } from "vitest";

import { formatDateIST, formatDateTimeIST, todayIstIso } from "@/lib/datetime";

describe("formatDateTimeIST", () => {
  it("converts UTC timestamps to Asia/Kolkata (IST) with YYYY-MM-DD HH:MM IST format", () => {
    expect(formatDateTimeIST("2026-12-03T05:21:00Z")).toBe("2026-12-03 10:51 IST");
    expect(formatDateTimeIST("2026-12-06T18:30:00Z")).toBe("2026-12-07 00:00 IST");
    expect(formatDateTimeIST("2031-03-05T09:04:59Z")).toBe("2031-03-05 14:34 IST");
  });

  it("returns a dash for missing or invalid inputs", () => {
    expect(formatDateTimeIST(null)).toBe("—");
    expect(formatDateTimeIST(undefined)).toBe("—");
    expect(formatDateTimeIST("")).toBe("—");
    expect(formatDateTimeIST("not a date")).toBe("—");
  });
});

describe("formatDateIST", () => {
  it("converts UTC timestamps to IST calendar dates and preserves bare YYYY-MM-DD dates", () => {
    expect(formatDateIST("2026-11-27T23:30:00Z")).toBe("2026-11-28");
    expect(formatDateIST("2026-12-15")).toBe("2026-12-15");
    expect(formatDateIST("2026-12-03T05:21:00Z")).toBe("2026-12-03");
  });

  it("returns a dash for missing or invalid inputs", () => {
    expect(formatDateIST(null)).toBe("—");
    expect(formatDateIST(undefined)).toBe("—");
    expect(formatDateIST("not a date")).toBe("—");
  });
});

describe("todayIstIso", () => {
  it("returns today's IST date as YYYY-MM-DD", () => {
    expect(todayIstIso(new Date("2026-11-29T19:00:00Z"))).toBe("2026-11-30");
    expect(todayIstIso(new Date("2026-11-29T10:00:00Z"))).toBe("2026-11-29");
  });
});
