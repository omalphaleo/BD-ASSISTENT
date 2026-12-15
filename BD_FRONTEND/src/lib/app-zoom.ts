/**
 * The page zoom the app opens at (T-230), as a number for the few places that measure the window.
 *
 * Needed because `html { zoom: var(--app-zoom) }` (globals.css) makes the page look like a 60%
 * browser zoom, but pointer positions, element rectangles and the window size are still reported in
 * unzoomed pixels. Code that places something with `position: fixed` or turns a pointer position
 * into a width divides by this factor to get the page's own pixels. The CSS variable is the single
 * source: change `--app-zoom` there and everything follows.
 */

/** The zoom factor from `--app-zoom` (1 when unset, unparsable or outside a browser). */
export function appZoom(): number {
  if (typeof document === "undefined") return 1;
  const raw = getComputedStyle(document.documentElement).getPropertyValue("--app-zoom");
  const value = Number.parseFloat(raw);
  return Number.isFinite(value) && value > 0 ? value : 1;
}
