"use client";

/**
 * The shared Accordion: a section whose whole header is the toggle.
 *
 * Needed so expandable sections behave the same everywhere: the entire header row is one button
 * (not just the chevron), `aria-expanded` and `aria-controls` tell assistive technology its state,
 * and the body is not rendered while closed. Open state is uncontrolled unless `open` is passed.
 * `actions` (for example an "Open campaign" link) sit at the right of the header, outside the
 * toggle button, because a link cannot live inside a button.
 */
import { useId, useState, type ReactNode } from "react";

import styles from "@/components/ui/ui.module.css";

/** Renders the header button and, when open, the body. */
export default function Accordion({
  title,
  summary,
  actions,
  children,
  defaultOpen = false,
  open: controlledOpen,
  onToggle,
  headingLevel = 2,
}: Readonly<{
  title: ReactNode;
  /** Short text beside the title while closed (counts, status). */
  summary?: ReactNode;
  /** Controls shown at the right of the header, next to (not inside) the toggle. */
  actions?: ReactNode;
  children: ReactNode;
  defaultOpen?: boolean;
  open?: boolean;
  onToggle?: (open: boolean) => void;
  /** Keeps the heading order logical for the page it sits in. */
  headingLevel?: 2 | 3 | 4;
}>) {
  const [innerOpen, setInnerOpen] = useState(defaultOpen);
  const open = controlledOpen ?? innerOpen;
  const bodyId = useId();
  const Heading = `h${headingLevel}` as const;
  function toggle() {
    onToggle?.(!open);
    if (controlledOpen === undefined) setInnerOpen(!open);
  }
  return (
    <section className={styles.accordion}>
      <div className={styles.accordionHead}>
      <Heading className={styles.accordionHeading}>
        <button
          type="button"
          className={styles.accordionButton}
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={toggle}
        >
          <span className={styles.accordionTitle}>{title}</span>
          {summary && <span className={styles.accordionSummary}>{summary}</span>}
          <span aria-hidden="true" className={open ? styles.headChevronOpen : styles.headChevron} />
        </button>
      </Heading>
      {actions && <div className={styles.accordionActions}>{actions}</div>}
      </div>
      {open && (
        <div id={bodyId} className={styles.accordionBody}>
          {children}
        </div>
      )}
    </section>
  );
}
