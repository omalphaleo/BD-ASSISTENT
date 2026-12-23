"use client";

/**
 * The email HTML in a sandboxed iframe (task M5-A8; sizing reworked in T-457).
 *
 * Needed because the stored email body is never injected into the page: the sandbox switches
 * scripts, forms, popups and navigation off, so the preview can only be looked at. It also means the
 * Unsubscribe button inside the preview does not open a mail client; it is a visual check only.
 * T-457: the app is shown at CSS zoom (`--app-zoom`, T-230) and an iframe inherits it, so the
 * email's own 14px text looked like 8px. A style tag put BEFORE the email (the email HTML itself
 * is untouched) cancels that zoom inside the frame, and the frame is sized to the email's height.
 * `allow-same-origin` is the only permission added, and only so the page can read the height:
 * without `allow-scripts` nothing in the email can run.
 * T-460: `fullPage` (the Outbox detail page) shows the whole email with no height cap and no inner
 * scrollbar, re-measured when fonts or images load; the width comes from the page's column. Without
 * it (the preview panel) the frame keeps its 75vh cap and scrolls inside.
 * T-463: on the full page the email is wrapped in `#email-root` and THAT block is measured (height
 * plus 16px, 120px minimum): a document is never shorter than its frame, so measuring it could not
 * shrink the frame again.
 */
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";

import { appZoom, designZoom } from "@/lib/app-zoom";

/** Widest the recipient view gets; the frame is left-aligned under the heading. */
const MAX_FRAME_WIDTH_PX = 900;
/** Smallest frame height, so a one-line email still shows as a box. */
const MIN_FRAME_HEIGHT_PX = 200;
/** Share of the window the preview PANEL's frame may take before it scrolls inside (not the full page). */
const PANEL_MAX_HEIGHT_WINDOW_SHARE = 0.75;
/** Smallest height of the full-page frame, so an empty email does not collapse (T-463). */
const MIN_FULL_PAGE_HEIGHT_PX = 120;
/** Room added under the measured email on the full page (T-463). */
const CONTENT_BUFFER_PX = 16;
/** A new height is only applied when it differs by more than this, which stops a resize loop. */
const HEIGHT_TOLERANCE_PX = 1;
/** Inner margin of the full-page email, top/bottom then left/right, in on-screen pixels (T-465). The
 * wrapper carries it, so its measured height already includes it. */
const EMAIL_PADDING_CSS = "24px 32px";
/** Id of the block that wraps the email on the full page; it is what gets measured. */
const EMAIL_ROOT_ID = "email-root";

/** No subscription: the zoom is fixed for the life of the page. */
function subscribeToNothing(): () => void {
  return () => undefined;
}

/** The zoom the server renders with (it cannot read the browser's). */
function serverZoom(): number {
  return 1;
}

/** Renders the HTML as the recipient would see it, isolated from the application. */
export default function SandboxedEmail({
  html,
  fullPage = false,
}: Readonly<{ html: string; fullPage?: boolean }>) {
  const frame = useRef<HTMLIFrameElement>(null);
  const observer = useRef<ResizeObserver | null>(null);
  // The app zoom never changes while the page is open, so there is nothing to subscribe to; the
  // server snapshot is 1, which keeps hydration matching (the frame then re-renders once with the
  // real zoom). No effect sets state for it.
  const zoom = useSyncExternalStore(subscribeToNothing, designZoom, serverZoom);
  const [height, setHeight] = useState(fullPage ? MIN_FULL_PAGE_HEIGHT_PX : MIN_FRAME_HEIGHT_PX);

  /** Sets the frame height to the email's own height (frame pixels), within the minimum and cap. */
  const fit = useCallback(() => {
    const doc = frame.current?.contentDocument;
    if (!doc?.documentElement) return;
    if (fullPage) {
      // The email's own wrapper is measured, never the document: a document is at least as tall
      // as the frame, so it could not shrink. No cap: a long email makes the PAGE scroll.
      const root = doc.getElementById(EMAIL_ROOT_ID);
      if (!root) return;
      const next = Math.max(
        MIN_FULL_PAGE_HEIGHT_PX,
        Math.ceil(root.getBoundingClientRect().height) + CONTENT_BUFFER_PX,
      );
      setHeight((current) => (Math.abs(next - current) > HEIGHT_TOLERANCE_PX ? next : current));
      return;
    }
    const content = Math.ceil(doc.documentElement.scrollHeight);
    const cap = (window.innerHeight * PANEL_MAX_HEIGHT_WINDOW_SHARE) / appZoom();
    setHeight(Math.max(MIN_FRAME_HEIGHT_PX, Math.min(content, cap)));
  }, [fullPage]);

  /** After the email loads: measure, and measure again when fonts, images or the layout change. */
  const onLoad = useCallback(() => {
    fit();
    if (!fullPage) return;
    const doc = frame.current?.contentDocument;
    if (!doc) return;
    void doc.fonts?.ready.then(fit);
    for (const image of Array.from(doc.images)) image.addEventListener("load", fit);
    // Any later change of the email's own height (late images, wrapping) is picked up too. The
    // observer comes from this page and watches the same-origin frame's element; where there is
    // none (jsdom), the measure on load, on resize and on font and image load still applies.
    observer.current?.disconnect();
    if (typeof ResizeObserver !== "undefined") {
      observer.current = new ResizeObserver(fit);
      const root = doc.getElementById(EMAIL_ROOT_ID);
      if (root) observer.current.observe(root);
      // The frame's own width (a window or column change) reflows the email, so watch it too.
      if (frame.current) observer.current.observe(frame.current);
    }
  }, [fit, fullPage]);

  // Stop watching the email when this component goes away.
  useEffect(() => () => observer.current?.disconnect(), []);

  // The width changes with the window, which reflows the email, so measure again then.
  useEffect(() => {
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, [fit]);

  // The design zoom is cancelled inside the frame; --ui-scale still applies, as to the whole app.
  // Full page: the document itself never shows a scrollbar either (the frame grows instead).
  const fullPageRule = fullPage
    ? `html,body{height:auto;min-height:0;margin:0;overflow:hidden}#${EMAIL_ROOT_ID}{display:flow-root;box-sizing:border-box;padding:${EMAIL_PADDING_CSS}}`
    : "";
  const baseStyle = `<style>html{zoom:${1 / zoom}}${fullPageRule}</style>`;
  // Full page: the email is wrapped (not edited) in one block, which is the thing measured.
  const srcDocument = fullPage ? `${baseStyle}<div id="${EMAIL_ROOT_ID}">${html}</div>` : baseStyle + html;
  return (
    <iframe
      ref={frame}
      title="Email as the recipient sees it"
      sandbox="allow-same-origin"
      srcDoc={srcDocument}
      onLoad={onLoad}
      style={{
        display: "block",
        width: "100%",
        maxWidth: fullPage ? undefined : MAX_FRAME_WIDTH_PX,
        height,
        // Only the page scrolls for a long email (full page); the frame never shows its own bar.
        overflow: fullPage ? "hidden" : undefined,
        borderRadius: "var(--radius-control)",
        border: "1px solid var(--border-subtle)",
        background: "#fff",
      }}
    />
  );
}
