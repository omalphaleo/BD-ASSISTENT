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
  // Dashboard: house outline (T-583, matches the reference sidebar).
  "/dashboard": (
    <>
      <path d="M4 10.5 12 4l8 6.5V19a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 19v-8.5Z" />
      <path d="M9.5 20.5v-6h5v6" />
    </>
  ),
  // Import: arrow down into a tray.
  "/leads/import": (
    <>
      <path d="M12 4v10M8 10.5l4 4 4-4" />
      <path d="M4 15v3.5A1.5 1.5 0 0 0 5.5 20h13a1.5 1.5 0 0 0 1.5-1.5V15" />
    </>
  ),
  // Opt-outs: circle with a slash.
  "/opt-outs": (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="m6 6 12 12" />
    </>
  ),
  // Replies: reply arrow.
  "/replies": (
    <>
      <path d="M9.5 7 4 12l5.5 5" />
      <path d="M4 12h9a7 7 0 0 1 7 7" />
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
  // Campaigns: megaphone.
  "/campaigns": (
    <>
      <path d="M4 10v4h3l8 4.5v-13L7 10H4Z" />
      <path d="M7 14l1.2 5h2.3l-1-4.5" />
      <path d="M18.5 9.5a3.5 3.5 0 0 1 0 5" />
    </>
  ),
  // Review: star.
  "/review": (
    <path d="m12 3.8 2.5 5.1 5.6.8-4.05 3.95.95 5.6L12 16.6l-5 2.65.95-5.6L3.9 9.7l5.6-.8L12 3.8Z" />
  ),
  // Outbox: envelope.
  "/outbox": (
    <>
      <rect x="3.5" y="5.5" width="17" height="13" rx="2" />
      <path d="m4 7 8 6 8-6" />
    </>
  ),
  // Email Settings (/content/voice): an open envelope, from the same set as the Outbox envelope (T-627).
  "/content/voice": (
    <>
      <path d="M4 10 12 4.5 20 10v8a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 18v-8Z" />
      <path d="m4.5 10.5 7.5 5.5 7.5-5.5" />
    </>
  ),
  // Knowledge base: book standing on a shelf line.
  "/content/knowledge": (
    <>
      <path d="M6.5 3.5h11a1 1 0 0 1 1 1v15a1 1 0 0 1-1 1h-11a2 2 0 0 1-2-2V5.5a2 2 0 0 1 2-2Z" />
      <path d="M4.5 17.5a2 2 0 0 1 2-2h12" />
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
    // Gear (T-583): a toothed ring around a small circle.
    <>
      <circle cx="12" cy="12" r="2.8" />
      <path d="M10.4 3.8h3.2l.5 2.1 1.6.9 2.1-.6 1.6 2.8-1.5 1.6v1.8l1.5 1.6-1.6 2.8-2.1-.6-1.6.9-.5 2.1h-3.2l-.5-2.1-1.6-.9-2.1.6-1.6-2.8 1.5-1.6v-1.8L4.6 9l1.6-2.8 2.1.6 1.6-.9.5-2.1Z" />
    </>
  ),
};

/** Renders the icon for a page path (or the Admin menu key); a dot when there is none. */
export default function NavIcon({ iconKey }: Readonly<{ iconKey: string }>) {
  return (
    <svg className="side-icon" viewBox="0 0 24 24" width="24" height="24" aria-hidden="true" {...STROKE}>
      {DRAWINGS[iconKey] ?? <circle cx="12" cy="12" r="2" />}
    </svg>
  );
}
