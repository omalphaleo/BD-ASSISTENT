/**
 * Small inline icons of the Review and Campaigns lists: status glyphs, chevron, eye, plus and the "more" dots.
 *
 * Needed so the redesigned Review page has icons without adding an icon package. All are
 * decorative (`aria-hidden`), drawn with `currentColor` so they follow the status colour, and hold
 * no logic.
 */
import type { ReactNode } from "react";

/** Which glyph to draw. */
export type ReviewIconKind =
  | "all"
  | "needs_attention"
  | "ready"
  | "waiting_for_approval"
  | "approved"
  | "rejected"
  | "generating"
  | "chevron"
  | "eye"
  | "draft"
  | "play"
  | "pause"
  | "plus"
  | "more"
  | "pass"
  | "warning"
  | "fail";

const PATHS: Record<ReviewIconKind, ReactNode> = {
  all: (
    <>
      <path d="M3 7l7-4 7 4-7 4-7-4z" />
      <path d="M3 11l7 4 7-4" />
    </>
  ),
  needs_attention: (
    <>
      <path d="M10 3l8 14H2L10 3z" />
      <path d="M10 8v4M10 14.5v.01" />
    </>
  ),
  ready: (
    <>
      <circle cx="10" cy="10" r="7.5" />
      <path d="M6.5 10.2l2.4 2.4 4.6-4.8" />
    </>
  ),
  waiting_for_approval: (
    <>
      <circle cx="10" cy="10" r="7.5" />
      <path d="M10 5.5V10l3 2" />
    </>
  ),
  approved: (
    <>
      <path d="M10 2.5l6 2.2v4.6c0 4-2.6 6.6-6 8.2-3.4-1.6-6-4.2-6-8.2V4.7l6-2.2z" />
      <path d="M7.2 9.8l2 2 3.6-3.8" />
    </>
  ),
  rejected: (
    <>
      <circle cx="10" cy="10" r="7.5" />
      <path d="M7.5 7.5l5 5M12.5 7.5l-5 5" />
    </>
  ),
  generating: (
    <>
      <path d="M16 10a6 6 0 11-2-4.5" />
      <path d="M16 3.5V6h-2.5" />
    </>
  ),
  chevron: <path d="M7 4l6 6-6 6" />,
  draft: (
    <>
      <path d="M3 17l1-4L13.5 3.5a1.8 1.8 0 012.5 2.5L6.5 15.5 3 17z" />
      <path d="M12 5l3 3" />
    </>
  ),
  play: <path d="M6 4l10 6-10 6V4z" />,
  pause: <path d="M7 4v12M13 4v12" />,
  plus: <path d="M10 4v12M4 10h12" />,
  more: (
    <>
      <circle cx="4.5" cy="10" r="1" />
      <circle cx="10" cy="10" r="1" />
      <circle cx="15.5" cy="10" r="1" />
    </>
  ),
  eye: (
    <>
      <path d="M1.5 10S5 4.5 10 4.5 18.5 10 18.5 10 15 15.5 10 15.5 1.5 10 1.5 10z" />
      <circle cx="10" cy="10" r="2.4" />
    </>
  ),
  pass: (
    <>
      <circle cx="10" cy="10" r="7.5" />
      <path d="M6.5 10.2l2.4 2.4 4.6-4.8" />
    </>
  ),
  warning: (
    <>
      <path d="M10 3l8 14H2L10 3z" />
      <path d="M10 8v4M10 14.5v.01" />
    </>
  ),
  fail: (
    <>
      <circle cx="10" cy="10" r="7.5" />
      <path d="M7.5 7.5l5 5M12.5 7.5l-5 5" />
    </>
  ),
};

/** Renders one icon at `size` pixels. */
export default function ReviewIcon({
  kind,
  size = 20,
}: Readonly<{ kind: ReviewIconKind; size?: number }>) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {PATHS[kind]}
    </svg>
  );
}
