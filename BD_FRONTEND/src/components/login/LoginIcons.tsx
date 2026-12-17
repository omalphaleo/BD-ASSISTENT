/**
 * Inline SVG icons and illustrations of the login page (T-538).
 *
 * Needed so the redesigned login screen carries no image files or icon library: every symbol is
 * drawn here once, decorative (aria-hidden), and coloured through `currentColor` or its own
 * gradient. LoginShell, LoginForm and the feature list import them; nothing else uses them.
 */
import type { ReactNode } from "react";

/** Common wrapper: decorative, sized by CSS or the `size` prop. */
function Icon({ size = 20, children }: Readonly<{ size?: number; children: ReactNode }>) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {children}
    </svg>
  );
}

/** Envelope: the email field and the "email sequences" feature. */
export function MailIcon({ size }: Readonly<{ size?: number }>) {
  return (
    <Icon size={size}>
      <rect x="3" y="5" width="18" height="14" rx="2" fill="currentColor" stroke="none" />
      <path d="m3.5 7 8.5 6.5L20.5 7" stroke="#ffffff" />
    </Icon>
  );
}

/** Padlock: the password field. */
export function LockIcon({ size }: Readonly<{ size?: number }>) {
  return (
    <Icon size={size}>
      <rect x="5" y="10.5" width="14" height="10" rx="2" fill="currentColor" stroke="none" />
      <path d="M8 10.5V8a4 4 0 0 1 8 0v2.5" />
    </Icon>
  );
}

/** Open eye: shown while the password is hidden (press to show it). */
export function EyeIcon({ size }: Readonly<{ size?: number }>) {
  return (
    <Icon size={size}>
      <path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z" />
      <circle cx="12" cy="12" r="3" />
    </Icon>
  );
}

/** Crossed eye: shown while the password is visible (press to hide it). */
export function EyeOffIcon({ size }: Readonly<{ size?: number }>) {
  return (
    <Icon size={size}>
      <path d="M2 12s3.6-7 10-7c2 0 3.7.7 5.2 1.6M22 12s-3.6 7-10 7c-2 0-3.7-.7-5.2-1.6" />
      <path d="M9.9 9.9a3 3 0 0 0 4.2 4.2M3 3l18 18" />
    </Icon>
  );
}

/** Right arrow: the Sign In button. */
export function ArrowRightIcon({ size }: Readonly<{ size?: number }>) {
  return (
    <Icon size={size}>
      <path d="M5 12h14M13 6l6 6-6 6" strokeWidth={2.4} />
    </Icon>
  );
}

/** Bar chart: the "track performance" feature. */
export function BarChartIcon({ size }: Readonly<{ size?: number }>) {
  return (
    <Icon size={size}>
      <rect x="4" y="12" width="4" height="8" rx="1" fill="currentColor" stroke="none" />
      <rect x="10" y="7" width="4" height="13" rx="1" fill="currentColor" stroke="none" />
      <rect x="16" y="3" width="4" height="17" rx="1" fill="currentColor" stroke="none" />
    </Icon>
  );
}

/** Lightning bolt: the "scale your outreach" feature. */
export function BoltIcon({ size }: Readonly<{ size?: number }>) {
  return (
    <Icon size={size}>
      <path d="M13.5 2 5 13.5h6L10 22l9-12h-6.2L13.5 2Z" fill="currentColor" stroke="none" />
    </Icon>
  );
}

/** Shield with a check: the "Secure & Trusted" footer. */
export function ShieldCheckIcon({ size }: Readonly<{ size?: number }>) {
  return (
    <Icon size={size}>
      <path d="M12 2.5 4.5 5.5v5.7c0 4.6 3.1 8.4 7.5 9.8 4.4-1.4 7.5-5.2 7.5-9.8V5.5L12 2.5Z" fill="currentColor" stroke="none" />
      <path d="m8.6 12.2 2.4 2.4 4.6-4.8" stroke="#ffffff" strokeWidth={2.2} />
    </Icon>
  );
}

/** The "A" brand mark: two leaning strokes, teal to blue gradient, drawn for this page. */
export function BrandMark({ size = 68 }: Readonly<{ size?: number }>) {
  return (
    <svg
      width={size}
      height={size * 0.82}
      viewBox="0 0 66 54"
      aria-hidden="true"
      focusable="false"
    >
      <defs>
        <linearGradient id="login-mark-a" x1="0" y1="1" x2="1" y2="0">
          <stop offset="0" stopColor="#14b8a6" />
          <stop offset="1" stopColor="#0ea5c6" />
        </linearGradient>
        <linearGradient id="login-mark-b" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#1ca3d8" />
          <stop offset="1" stopColor="#1456d8" />
        </linearGradient>
      </defs>
      <path d="M26 2 0 52h17l13-27L26 2Z" fill="url(#login-mark-a)" />
      <path d="M26 2h9l31 50H48L26 2Z" fill="url(#login-mark-b)" />
      <path d="M22 36h22l4 8H18l4-8Z" fill="#ffffff" opacity="0.55" />
    </svg>
  );
}

/** Soft paper plane with a dashed looping path behind it (decorative illustration). */
export function PaperPlaneIllustration() {
  return (
    <svg
      viewBox="0 0 420 200"
      width="100%"
      height="100%"
      aria-hidden="true"
      focusable="false"
      preserveAspectRatio="xMinYMid meet"
    >
      <defs>
        <linearGradient id="login-plane-a" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#5aa9f7" />
          <stop offset="1" stopColor="#8cc4fb" />
        </linearGradient>
      </defs>
      <path
        d="M10 168C70 188 130 178 170 150c24-17 6-52-18-44s-14 38 14 40c40 3 92-30 130-52"
        fill="none"
        stroke="#8bbcf0"
        strokeWidth="2"
        strokeDasharray="7 8"
        strokeLinecap="round"
      />
      <path d="M270 80 392 22 340 130 316 100Z" fill="url(#login-plane-a)" opacity="0.95" />
      <path d="M316 100 392 22 330 112 322 146Z" fill="#3f86e6" opacity="0.55" />
      <path d="M270 80 316 100 322 146Z" fill="#c4def9" opacity="0.9" />
    </svg>
  );
}
