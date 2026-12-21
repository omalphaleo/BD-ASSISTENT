/**
 * The shared PageHeader: an optional back link (detail pages), the title, a short description,
 * right-aligned page actions and an optional tab row directly underneath. Tabs are never above
 * the title.
 *
 * Needed so every page opens with the same hierarchy (24px title, one-line description, actions on
 * the same row) instead of each page building its own heading block.
 */
import Link from "next/link";
import type { ReactNode } from "react";

import styles from "@/components/ui/ui.module.css";

/** Renders the header; `tabs` (for example a status nav) sits under the title row. */
export default function PageHeader({
  title,
  description,
  actions,
  actionsClassName,
  tabs,
  titleExtra,
  back,
}: Readonly<{
  /** Omit on pages whose heading is a breadcrumb drawn above the tab bar. */
  title?: string;
  description?: ReactNode;
  actions?: ReactNode;
  /** Extra class on the actions row, for page-specific styling or tests. */
  actionsClassName?: string;
  tabs?: ReactNode;
  /** Small control placed on the title row after the title (for example a view switch). */
  titleExtra?: ReactNode;
  /** Back link for detail pages, shown above the title, for example Back to campaigns. */
  back?: Readonly<{ href: string; label: string }>;
}>) {
  return (
    <header className={styles.pageHeader}>
      {back && (
        <Link href={back.href} className={styles.backLink}>
          <span aria-hidden="true">←</span> {back.label}
        </Link>
      )}
      <div className={styles.pageHeaderRow}>
        <div>
          {/* No title: the page's h1 is a PageBreadcrumb above the tab bar (Settings pages). */}
          {title && (
            <div className={styles.pageActions}>
              <h1 className={styles.pageTitle}>{title}</h1>
              {titleExtra}
            </div>
          )}
          {description && <p className={styles.pageDescription}>{description}</p>}
        </div>
        {actions && (
          <div className={`${styles.pageActions} ${actionsClassName ?? ""}`.trim()}>{actions}</div>
        )}
      </div>
      {tabs}
    </header>
  );
}
