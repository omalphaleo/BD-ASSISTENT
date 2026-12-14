/**
 * The shared Badge: a small read-only pill for a count or a status.
 *
 * Needed so statuses and counts look the same on every page. Colour is never the only signal:
 * the text always says what it is.
 */
import type { ReactNode } from "react";

import styles from "@/components/ui/ui.module.css";

/**
 * The five status sets of the design (neutral, info, success, warning, danger) plus "accent".
 * "ok", "warn" and "error" are the older names of success, warning and danger and still work.
 */
export type BadgeTone =
  | "neutral"
  | "accent"
  | "info"
  | "success"
  | "warning"
  | "danger"
  | "ok"
  | "warn"
  | "error";

const TONE_CLASS: Record<BadgeTone, string> = {
  neutral: "",
  accent: "accent",
  info: "info",
  success: "ok",
  ok: "ok",
  warning: "warn",
  warn: "warn",
  danger: "error",
  error: "error",
};

/** Renders a pill; "neutral" is the default grey. */
export default function Badge({
  tone = "neutral",
  children,
  title,
}: Readonly<{ tone?: BadgeTone; children: ReactNode; title?: string }>) {
  return (
    <span className={`${styles.badge} ${TONE_CLASS[tone] ? styles[TONE_CLASS[tone]] : ""}`.trim()} title={title}>
      {children}
    </span>
  );
}
