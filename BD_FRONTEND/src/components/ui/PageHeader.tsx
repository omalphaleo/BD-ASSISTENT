/**
 * The shared PageHeader: title, short description, right-aligned page actions and an optional
 * tab row directly underneath.
 *
 * Needed so every page opens with the same hierarchy (24px title, one-line description, actions on
 * the same row) instead of each page building its own heading block.
 */
import type { ReactNode } from "react";

import styles from "@/components/ui/ui.module.css";

/** Renders the header; `tabs` (for example a status nav) sits under the title row. */
export default function PageHeader({
  title,
  description,
  actions,
  tabs,
  titleExtra,
}: Readonly<{
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  tabs?: ReactNode;
  /** Small control placed on the title row after the title (for example a view switch). */
  titleExtra?: ReactNode;
}>) {
  return (
    <header className={styles.pageHeader}>
      <div className={styles.pageHeaderRow}>
        <div>
          <div className={styles.pageActions}>
            <h1 className={styles.pageTitle}>{title}</h1>
            {titleExtra}
          </div>
          {description && <p className={styles.pageDescription}>{description}</p>}
        </div>
        {actions && <div className={styles.pageActions}>{actions}</div>}
      </div>
      {tabs}
    </header>
  );
}
