/**
 * The shared StatCard: one headline number with its label.
 *
 * Needed so dashboards and report headers show counts the same way: a 14px label, the number in
 * the large stat size (formatted with thousands separators, "5,868"), and an optional hint.
 * Pass `href` to make the whole card a link; otherwise it is plain text. Pass `badge` (a Badge) to
 * flag a card that needs attention: it sits beside the label so the warning is text, not colour.
 */
import Link from "next/link";
import type { ReactNode } from "react";

import styles from "@/components/ui/ui.module.css";

/** Renders the card; numbers are formatted with thousands separators. */
export default function StatCard({
  label,
  value,
  hint,
  href,
  badge,
}: Readonly<{
  label: string;
  value: number | string;
  hint?: ReactNode;
  href?: string;
  badge?: ReactNode;
}>) {
  const shown = typeof value === "number" ? value.toLocaleString("en-US") : value;
  const body = (
    <>
      <span className={styles.statHead}>
        <span className={styles.statLabel}>{label}</span>
        {badge}
      </span>
      <span className={styles.statValue}>{shown}</span>
      {hint && <span className={styles.statHint}>{hint}</span>}
    </>
  );
  return href ? (
    <Link href={href} className={`${styles.statCard} ${styles.statCardLink}`}>
      {body}
    </Link>
  ) : (
    <div className={styles.statCard}>{body}</div>
  );
}
