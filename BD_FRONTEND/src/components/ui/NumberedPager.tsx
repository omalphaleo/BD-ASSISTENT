/**
 * The numbered pager footer: "Showing X–Y of N", an optional "Rows per page" select and
 * previous, page-number and next buttons.
 *
 * Needed so the DataTable and any list that is not a table (the Review campaign list, T-535) draw
 * exactly the same pager from one place. It only calls `onPageChange` / `onPageSizeChange`; the
 * caller owns the page and the data.
 */
import Select from "@/components/ui/Select";
import styles from "@/components/ui/ui.module.css";

/** What the pager needs; the same shape as the DataTable's `pagination` prop. */
export type NumberedPagerState = Readonly<{
  /** First page is 1. */
  page: number;
  pageSize: number;
  total: number;
  onPageChange: (page: number) => void;
  /** With `onPageSizeChange`, adds a "Rows per page" dropdown. */
  pageSizeOptions?: readonly number[];
  onPageSizeChange?: (pageSize: number) => void;
}>;

/** The page numbers to show: first, last and the current page with one neighbour; null is a gap. */
export function pageWindow(page: number, pageCount: number): (number | null)[] {
  const wanted = new Set([1, pageCount, page - 1, page, page + 1]);
  const pages = [...wanted].filter((n) => n >= 1 && n <= pageCount).sort((a, b) => a - b);
  const out: (number | null)[] = [];
  pages.forEach((n, index) => {
    if (index > 0 && n - pages[index - 1] > 1) out.push(null);
    out.push(n);
  });
  return out;
}

/** Renders the footer; draws nothing when there are no rows. */
export default function NumberedPager({
  pagination,
  noun,
}: Readonly<{ pagination: NumberedPagerState; noun: readonly [string, string] }>) {
  const pageCount = Math.max(1, Math.ceil(pagination.total / pagination.pageSize));
  if (pagination.total <= 0) return null;
  return (
    <nav className={styles.pagerNumbered} aria-label="Pagination">
      <span className={styles.pagerShowing}>
        Showing {((pagination.page - 1) * pagination.pageSize + 1).toLocaleString("en-US")}–
        {Math.min(pagination.page * pagination.pageSize, pagination.total).toLocaleString("en-US")} of{" "}
        {pagination.total.toLocaleString("en-US")} {pagination.total === 1 ? noun[0] : noun[1]}
      </span>
      <div className={styles.pagerControls}>
        {pagination.pageSizeOptions && pagination.onPageSizeChange && (
          <Select
            label="Rows per page"
            wrapperClassName={styles.pagerRows}
            value={pagination.pageSize}
            onChange={(event) => pagination.onPageSizeChange?.(Number(event.target.value))}
          >
            {pagination.pageSizeOptions.map((size) => (
              <option key={size} value={size}>
                {size}
              </option>
            ))}
          </Select>
        )}
        <div className={styles.pageNumbers}>
          <button
            type="button"
            className={styles.pageNumber}
            disabled={pagination.page <= 1}
            title={pagination.page <= 1 ? "You are on the first page" : undefined}
            onClick={() => pagination.onPageChange(pagination.page - 1)}
          >
            Previous
          </button>
          {pageWindow(pagination.page, pageCount).map((entry, index) =>
            entry === null ? (
              <span key={`gap-${index}`} className={styles.pageGap} aria-hidden="true">
                …
              </span>
            ) : (
              <button
                key={entry}
                type="button"
                className={entry === pagination.page ? styles.pageNumberActive : styles.pageNumber}
                aria-label={`Page ${entry}`}
                aria-current={entry === pagination.page ? "page" : undefined}
                onClick={() => entry !== pagination.page && pagination.onPageChange(entry)}
              >
                {entry.toLocaleString("en-US")}
              </button>
            ),
          )}
          <button
            type="button"
            className={styles.pageNumber}
            disabled={pagination.page >= pageCount}
            title={pagination.page >= pageCount ? "You are on the last page" : undefined}
            onClick={() => pagination.onPageChange(pagination.page + 1)}
          >
            Next
          </button>
        </div>
      </div>
    </nav>
  );
}
