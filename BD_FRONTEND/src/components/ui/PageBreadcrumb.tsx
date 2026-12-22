/**
 * Heading-style breadcrumb for the Settings pages, for example `Settings › Configuration › Mailboxes`.
 *
 * Needed so every Settings page opens with the same bold path above its tab bar instead of a
 * separate title below it. The last item is the page's `<h1>` (not a link) and equals the active
 * tab name; earlier items are links when they have an `href`. The optional `plain` prop (Settings
 * pages, T-628) removes every underline, including on hover and focus; other pages keep the default.
 */
import Link from "next/link";

import styles from "@/components/ui/PageBreadcrumb.module.css";

export type BreadcrumbItem = Readonly<{ label: string; href?: string }>;

/** Renders the path; `items` must hold at least the active page as its last entry. */
export default function PageBreadcrumb({
  items,
  plain = false,
}: Readonly<{ items: readonly BreadcrumbItem[]; plain?: boolean }>) {
  const lastIndex = items.length - 1;
  return (
    <nav aria-label="Breadcrumb" className={plain ? `${styles.breadcrumb} ${styles.plain}` : styles.breadcrumb}>
      <ol className={styles.list}>
        {items.map((item, index) => (
          // The path is a short fixed list, so position is a stable key and a repeated label
          // can never collide.
          <li key={`${index}-${item.label}`} className={styles.item}>
            {index === lastIndex ? (
              <h1 className={styles.current} aria-current="page">
                {item.label}
              </h1>
            ) : item.href ? (
              <Link href={item.href} className={styles.link}>
                {item.label}
              </Link>
            ) : (
              <span className={styles.parent}>{item.label}</span>
            )}
            {index < lastIndex && (
              <span className={styles.separator} aria-hidden="true">
                ›
              </span>
            )}
          </li>
        ))}
      </ol>
    </nav>
  );
}
