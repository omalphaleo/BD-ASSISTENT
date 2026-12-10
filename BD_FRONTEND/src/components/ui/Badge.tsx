/**
 * The shared Badge: a small read-only pill for a count or a status.
 *
 * Needed so statuses and counts look the same on every page. Colour is never the only signal:
 * the text always says what it is.
 */
import type { ReactNode } from "react";

import styles from "@/components/ui/ui.module.css";

export type BadgeTone = "neutral" | "accent" | "ok" | "warn" | "info" | "error";

/** Renders a pill; "neutral" is the default grey. */
export default function Badge({
  tone = "neutral",
  children,
}: Readonly<{ tone?: BadgeTone; children: ReactNode }>) {
  return <span className={`${styles.badge} ${tone === "neutral" ? "" : styles[tone]}`.trim()}>{children}</span>;
}
