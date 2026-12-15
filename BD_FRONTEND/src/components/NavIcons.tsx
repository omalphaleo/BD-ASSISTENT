/**
 * Small line icons for the side navigation, one per top-level page.
 *
 * Needed because the sidebar shows an icon above every label (no icon library is installed, so
 * these are inline SVGs). `NavIcon` picks the drawing from the page path; an unknown path gets a
 * neutral dot, so a new page never breaks the menu. Decorative only (aria-hidden): the label next
 * to it names the item.
 */
import type { ReactNode } from "react";

/** Group key for the Admin menu, which has no page path of its own. */
export const ADMIN_MENU_ICON_KEY = "admin-menu";

const STROKE = {
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.8,
  strokeLinecap: "round",
  strokeLinejoin: "round",
} as const;

const DRAWINGS: Readonly<Record<string, ReactNode>> = {
  // Dashboard: four tiles.
  "/dashboard": (
    <>
      <rect x="4" y="4" width="7" height="7" rx="1.5" />
      <rect x="13" y="4" width="7" height="7" rx="1.5" />
      <rect x="4" y="13" width="7" height="7" rx="1.5" />
      <rect x="13" y="13" width="7" height="7" rx="1.5" />
    </>
  ),
  // Leads: two people.
  "/leads": (
    <>
      <circle cx="9" cy="8" r="3.2" />
      <path d="M3.5 19c0-3 2.5-5 5.5-5s5.5 2 5.5 5" />
      <circle cx="17" cy="9" r="2.4" />
      <path d="M16.5 14.2c2.4 0 4 1.6 4 4.3" />
    </>
  ),
  // Campaigns: paper plane.
  "/campaigns": (
    <>
      <path d="M21 4 10 14" />
      <path d="M21 4l-6.5 16-4.5-6-6-4.5L21 4Z" />
    </>
  ),
  // Review: check in a box.
  "/review": (
    <>
      <rect x="4" y="4" width="16" height="16" rx="2.5" />
      <path d="m8.5 12.3 2.4 2.4 4.6-5" />
    </>
  ),
  // Outbox: tray with an arrow.
  "/outbox": (
    <>
      <path d="M4 14v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4" />
      <path d="M4 14h4.5l1 2h5l1-2H20" />
      <path d="M12 4v7M9 7l3-3 3 3" />
    </>
  ),
  // Knowledge base: open book.
  "/content/knowledge": (
    <>
      <path d="M12 6.5C10.5 5.3 8.3 5 4 5v13c4.3 0 6.5.3 8 1.5 1.5-1.2 3.7-1.5 8-1.5V5c-4.3 0-6.5.3-8 1.5Z" />
      <path d="M12 6.5v13" />
    </>
  ),
  // Settings: sliders.
  "/settings": (
    <>
      <path d="M5 7h9M18 7h1M5 17h1M10 17h9" />
      <circle cx="16" cy="7" r="2" />
      <circle cx="8" cy="17" r="2" />
    </>
  ),
  // Admin: shield.
  "/admin": (
    <path d="M12 3.5 5 6v5.5c0 4.2 2.8 7.4 7 9 4.2-1.6 7-4.8 7-9V6l-7-2.5Z" />
  ),
  // Dev testing: flask.
  "/dev-testing": (
    <>
      <path d="M9.5 4h5M10.5 4v5.5L5.5 18a1.8 1.8 0 0 0 1.6 2.6h9.8a1.8 1.8 0 0 0 1.6-2.6l-5-8.5V4" />
      <path d="M8 15h8" />
    </>
  ),
  [ADMIN_MENU_ICON_KEY]: (
    <>
      <circle cx="12" cy="12" r="3" />
      <path d="M12 3.5v2.2M12 18.3v2.2M3.5 12h2.2M18.3 12h2.2M6 6l1.6 1.6M16.4 16.4 18 18M18 6l-1.6 1.6M7.6 16.4 6 18" />
    </>
  ),
};

/** Renders the icon for a page path (or the Admin menu key); a dot when there is none. */
export default function NavIcon({ iconKey }: Readonly<{ iconKey: string }>) {
  return (
    <svg className="side-icon" viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" {...STROKE}>
      {DRAWINGS[iconKey] ?? <circle cx="12" cy="12" r="2" />}
    </svg>
  );
}
