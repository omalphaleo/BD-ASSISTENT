/**
 * Tests of the one app scale (T-673).
 *
 * Needed because CSS media queries cannot read `--ui-scale`: this keeps their written widths in
 * step with it, so changing the one number cannot silently leave the breakpoints behind. Also checks
 * the numbers scripts use to measure the window.
 */
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { afterEach, describe, expect, it } from "vitest";

import { appZoom, designZoom, scaledBreakpoint, uiScale } from "@/lib/app-zoom";

const SOURCE = join(process.cwd(), "src");
// The design's breakpoints at scale 1; each stylesheet writes them times --ui-scale.
const BASES = [420, 560, 600, 720, 768, 800, 900, 960, 1000, 1024, 1100, 1200];

/** Every stylesheet of the app, comments removed. */
function stylesheets(): string[] {
  return readdirSync(SOURCE, { recursive: true, encoding: "utf8" })
    .filter((name) => name.endsWith(".css"))
    .map((name) => readFileSync(join(SOURCE, name), "utf8").replace(/\/\*[\s\S]*?\*\//g, ""));
}

const scale = Number(
  /--ui-scale:\s*([\d.]+)/.exec(readFileSync(join(SOURCE, "app/globals.css"), "utf8"))?.[1],
);

afterEach(() => document.documentElement.removeAttribute("style"));

describe("the app scale", () => {
  it("has every media query at a design breakpoint times --ui-scale", () => {
    // 685.98 is the "max-width: 1023px" partner of the 1024px breakpoint.
    const allowed = [...BASES.map((base) => Math.round(base * scale)), 685.98];
    const used = stylesheets()
      .flatMap((css) => css.match(/@media[^{]*/g) ?? [])
      .flatMap((query) => [...query.matchAll(/([\d.]+)px/g)].map((match) => Number(match[1])));

    expect(used.length).toBeGreaterThan(0);
    expect(used.filter((width) => !allowed.includes(width))).toEqual([]);
  });

  it("zooms the page by the design zoom times the scale", () => {
    document.documentElement.style.setProperty("--app-zoom", "0.6");
    document.documentElement.style.setProperty("--ui-scale", "0.67");

    expect(designZoom()).toBe(0.6);
    expect(uiScale()).toBe(0.67);
    expect(appZoom()).toBeCloseTo(0.402);
    expect(scaledBreakpoint(1000)).toBe(670);
  });

  it("reads 1 when the variables are missing", () => {
    expect([appZoom(), scaledBreakpoint(1024)]).toEqual([1, 1024]);
  });
});
