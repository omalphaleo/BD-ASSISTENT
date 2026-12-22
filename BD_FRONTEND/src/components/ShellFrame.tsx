"use client";

/**
 * The outer frame of the signed-in shell, with the show/hide state of the sidebar.
 *
 * Needed so a user can hide the left navigation and give the page the full width, and drag its
 * edge to make it wider or narrower. Both choices are kept in localStorage, so they survive a
 * reload; they are only display preferences and decide no access. `SidebarToggle` (in the top
 * strip) hides or shows it; `SidebarResizer` (on the sidebar's right edge) changes the width; the
 * CSS reads `data-sidebar` and `--sidebar-width` on the frame. Below 1024px the sidebar is already
 * replaced by the menu drawer, so both controls are hidden there.
 */
import { appZoom } from "@/lib/app-zoom";
import {
  createContext,
  useContext,
  useEffect,
  useState,
  type CSSProperties,
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
} from "react";

const STORAGE_KEY = "alphaleo.sidebar";
const WIDTH_KEY = "alphaleo.sidebar-width";

/** Default, smallest and largest sidebar width in pixels. */
export const SIDEBAR_DEFAULT_WIDTH = 276; // T-637: +15%
export const SIDEBAR_MIN_WIDTH = 138;
export const SIDEBAR_MAX_WIDTH = 368;
const KEY_STEP = 10;

/** Keeps a width inside the allowed range (whole pixels). */
export function clampSidebarWidth(value: number): number {
  return Math.min(SIDEBAR_MAX_WIDTH, Math.max(SIDEBAR_MIN_WIDTH, Math.round(value)));
}

type SidebarState = Readonly<{
  open: boolean;
  toggle: () => void;
  width: number;
  /** Sets the width while dragging (not saved until `saveWidth`). */
  setWidth: (width: number) => void;
  saveWidth: (width: number) => void;
}>;

const SidebarContext = createContext<SidebarState>({
  open: true,
  toggle: () => undefined,
  width: SIDEBAR_DEFAULT_WIDTH,
  setWidth: () => undefined,
  saveWidth: () => undefined,
});

/** Renders the shell's outer `div`; `children` are the sidebar and the content column. */
export default function ShellFrame({ children }: Readonly<{ children: ReactNode }>) {
  // Starts open on the server and the first client render; the saved choice is applied after mount.
  const [open, setOpen] = useState(true);
  const [width, setWidth] = useState(SIDEBAR_DEFAULT_WIDTH);

  useEffect(() => {
    // Reading browser storage after mount is the point of this effect.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (window.localStorage.getItem(STORAGE_KEY) === "closed") setOpen(false);
    const saved = Number(window.localStorage.getItem(WIDTH_KEY));
    if (Number.isFinite(saved) && saved > 0) setWidth(clampSidebarWidth(saved));
  }, []);

  function toggle() {
    const next = !open;
    setOpen(next);
    window.localStorage.setItem(STORAGE_KEY, next ? "open" : "closed");
  }

  return (
    <SidebarContext.Provider
      value={{
        open,
        toggle,
        width,
        setWidth: (next) => setWidth(clampSidebarWidth(next)),
        saveWidth: (next) => {
          const clamped = clampSidebarWidth(next);
          setWidth(clamped);
          window.localStorage.setItem(WIDTH_KEY, String(clamped));
        },
      }}
    >
      <div
        className="app-shell"
        data-sidebar={open ? "open" : "closed"}
        style={{ "--sidebar-width": `${width}px` } as CSSProperties}
      >
        {children}
      </div>
    </SidebarContext.Provider>
  );
}

/** The button in the top strip that hides or shows the sidebar. */
export function SidebarToggle() {
  const { open, toggle } = useContext(SidebarContext);
  const label = open ? "Hide sidebar" : "Show sidebar";
  return (
    <button
      type="button"
      className="icon-button sidebar-toggle"
      aria-label={label}
      title={label}
      aria-expanded={open}
      aria-controls="app-sidebar"
      onClick={toggle}
    >
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <rect x="3.5" y="4.5" width="17" height="15" rx="2" />
        <path d="M9.5 4.5v15" />
      </svg>
    </button>
  );
}

/**
 * The bare company mark at the top of the half-width sidebar rail, rendered only while the sidebar
 * is minimised (T-593, was a top-bar button in T-592). Clicking it opens the full sidebar again.
 * The lion-only image is `public/brand/alphaleo-mark.png`; CSS shows it on wide screens only
 * (narrow screens use the drawer) and draws no box around it.
 */
export function SidebarLogoButton() {
  const { open, toggle } = useContext(SidebarContext);
  if (open) return null;
  return (
    <button
      type="button"
      className="sidebar-logo-button"
      aria-label="Open sidebar menu"
      title="Open sidebar"
      aria-controls="app-sidebar"
      onClick={toggle}
    >
      {/* eslint-disable-next-line @next/next/no-img-element -- fixed local logo, no optimisation needed */}
      <img src="/brand/alphaleo-mark.png" alt="" />
    </button>
  );
}

/**
 * The drag handle on the sidebar's right edge. Drag it (mouse, touch or pen) to change the width,
 * use Left / Right arrows (10px) when it has focus, Home / End for the smallest / largest width,
 * or double-click to go back to the default. The width is saved when the drag ends.
 */
export function SidebarResizer() {
  const { width, setWidth, saveWidth } = useContext(SidebarContext);
  const [dragging, setDragging] = useState(false);

  function onPointerDown(event: PointerEvent<HTMLDivElement>) {
    // Optional call: jsdom (unit tests) has no pointer capture; browsers do.
    event.currentTarget.setPointerCapture?.(event.pointerId);
    setDragging(true);
  }

  function onPointerMove(event: PointerEvent<HTMLDivElement>) {
    // The sidebar starts at the left edge of the window, so the pointer position is the width.
    if (dragging) setWidth(event.clientX / appZoom());
  }

  function onPointerUp(event: PointerEvent<HTMLDivElement>) {
    if (!dragging) return;
    setDragging(false);
    saveWidth(event.clientX / appZoom());
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const next =
      event.key === "ArrowRight"
        ? width + KEY_STEP
        : event.key === "ArrowLeft"
          ? width - KEY_STEP
          : event.key === "Home"
            ? SIDEBAR_MIN_WIDTH
            : event.key === "End"
              ? SIDEBAR_MAX_WIDTH
              : null;
    if (next === null) return;
    event.preventDefault();
    saveWidth(next);
  }

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize sidebar"
      aria-valuenow={width}
      aria-valuemin={SIDEBAR_MIN_WIDTH}
      aria-valuemax={SIDEBAR_MAX_WIDTH}
      tabIndex={0}
      className={dragging ? "sidebar-resizer sidebar-resizer-active" : "sidebar-resizer"}
      title="Drag to resize, double-click to reset"
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={() => setDragging(false)}
      onDoubleClick={() => saveWidth(SIDEBAR_DEFAULT_WIDTH)}
      onKeyDown={onKeyDown}
    />
  );
}
