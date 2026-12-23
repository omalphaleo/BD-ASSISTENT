/**
 * The page zoom the app opens at (T-230, T-673), as numbers for the few places that measure the
 * window.
 *
 * Needed because `html { zoom: var(--page-zoom) }` (globals.css) shrinks the page, but pointer
 * positions, element rectangles and the window size are still reported in unzoomed pixels. Code
 * that places something with `position: fixed` or turns a pointer position into a width divides by
 * `appZoom()`. The CSS variables are the single source: `--app-zoom` (the design zoom, which the
 * stylesheets' "one screen pixel" `--u` cancels) times `--ui-scale` (the size of the whole app).
 */

/** A positive number from a root CSS variable (1 when unset, unparsable or outside a browser). */
function rootNumber(name: string): number {
  if (typeof document === "undefined") return 1;
  const raw = getComputedStyle(document.documentElement).getPropertyValue(name);
  const value = Number.parseFloat(raw);
  return Number.isFinite(value) && value > 0 ? value : 1;
}

/** `--app-zoom`: divides a length meant in the design's own "screen pixels". */
export function designZoom(): number {
  return rootNumber("--app-zoom");
}

/** `--ui-scale`: how large the app is compared with its design. */
export function uiScale(): number {
  return rootNumber("--ui-scale");
}

/** The zoom the page really has: what measured (unzoomed) pixels are divided by. */
export function appZoom(): number {
  return designZoom() * uiScale();
}

/** A window-width breakpoint of the design, matching the scaled one in the stylesheets. */
export function scaledBreakpoint(width: number): number {
  return Math.round(width * uiScale());
}
