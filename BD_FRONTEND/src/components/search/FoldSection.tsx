"use client";

/**
 * A foldable filter section: a heading button with a count pill and chevron, and a body (T-195).
 *
 * Needed so every group of filter controls (value lists, job title, company name, revenue) folds
 * and looks the same instead of each repeating the header markup. Starts closed unless
 * `defaultOpen` is set or the section already holds a value (`count` above zero), so an applied
 * choice is never hidden. Holds no rule and no filter state; the parent owns the values.
 */
import { useState, type ReactNode } from "react";

import styles from "@/components/search/search.module.css";

/** Renders the section: header button (title, count of chosen values) and, when open, `children`. */
export default function FoldSection({
  title,
  count,
  defaultOpen = false,
  children,
}: Readonly<{
  title: string;
  /** How many values are chosen in this section; shown as a pill and keeps the section open. */
  count: number;
  defaultOpen?: boolean;
  children: ReactNode;
}>) {
  const [open, setOpen] = useState(defaultOpen || count > 0);
  return (
    <section className={styles.section}>
      <button
        type="button"
        className={styles.sectionButton}
        aria-expanded={open}
        onClick={() => setOpen((current) => !current)}
      >
        <span>
          {title}
          {count > 0 && <span className={styles.count}>{count}</span>}
        </span>
        <svg
          className={`${styles.chevron} ${open ? styles.chevronOpen : ""}`}
          width="14"
          height="14"
          viewBox="0 0 16 16"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="M6 3.5 10.5 8 6 12.5" />
        </svg>
      </button>
      {open && <div className={styles.sectionBody}>{children}</div>}
    </section>
  );
}
