/**
 * The shared EmptyState: a title, a short explanation and one call to action.
 *
 * Needed so "nothing here" looks the same everywhere and always tells the user what to do next.
 * Use two different states for "no data at all" and "no matches for the filters".
 */
import type { ReactNode } from "react";

import styles from "@/components/ui/ui.module.css";

/** Renders the centred message; `action` is usually a Button or a link styled with buttonClass(). */
export default function EmptyState({
  title,
  description,
  action,
}: Readonly<{ title: string; description?: string; action?: ReactNode }>) {
  return (
    <div className={styles.empty}>
      <p className={styles.emptyTitle}>{title}</p>
      {description && <p className={styles.emptyText}>{description}</p>}
      {action && <div className={styles.emptyAction}>{action}</div>}
    </div>
  );
}
