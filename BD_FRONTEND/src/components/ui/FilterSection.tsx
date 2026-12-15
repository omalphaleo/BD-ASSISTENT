/**
 * The shared panel section: a card with a navy heading band and a body, optionally collapsible.
 *
 * Needed so every side-panel section (Search, Filters, Saved segments) has the same heading
 * treatment, border and padding. When `collapsible`, the heading is a button with aria-expanded,
 * aria-controls and an animated chevron (the animation stops for reduced-motion users). The body is
 * not rendered while closed, as the previous Filter by panel did.
 */
import type { ReactNode } from "react";

import styles from "@/components/ui/ui.module.css";

type Props = Readonly<{
  title: string;
  /** Accessible name of the section region. */
  regionLabel: string;
  children: ReactNode;
  /** Makes the heading a fold button; then `open` and `onToggle` are required. */
  collapsible?: boolean;
  open?: boolean;
  onToggle?: () => void;
  /** Id of the body, for aria-controls. */
  bodyId?: string;
  /** Overrides the heading button's accessible name (default: the title). */
  headingLabel?: string;
  /** A sub-section inside another panel: a plain heading and a top rule instead of its own card and band. */
  inline?: boolean;
  /** A small decorative icon shown before the title in the heading band. */
  icon?: ReactNode;
}>;

/** Renders `<section>` with the heading band and the body. */
export default function FilterSection({
  title,
  regionLabel,
  children,
  collapsible = false,
  open = true,
  onToggle,
  bodyId,
  headingLabel,
  inline = false,
  icon,
}: Props) {
  const shown = !collapsible || open;
  return (
    <section className={inline ? styles.panelInline : styles.panel} aria-label={regionLabel}>
      {collapsible ? (
        <button
          type="button"
          className={
            inline
              ? `${styles.headInline} ${styles.headButton}`
              : `${styles.head} ${styles.headButton} ${shown ? "" : styles.headClosed}`
          }
          aria-expanded={open}
          aria-controls={bodyId}
          aria-label={headingLabel}
          onClick={onToggle}
        >
          <span className={styles.headTitle}>
            {icon}
            <strong>{title}</strong>
          </span>
          <svg
            className={`${inline ? styles.headChevronInline : styles.headChevron} ${open ? styles.headChevronOpen : ""}`}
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
            <path d="M6 3l5 5-5 5" />
          </svg>
        </button>
      ) : (
        <div className={inline ? styles.headInline : styles.head}>
          <span className={styles.headTitle}>
            {icon}
            <strong>{title}</strong>
          </span>
        </div>
      )}
      {shown && <div id={bodyId}>{children}</div>}
    </section>
  );
}
