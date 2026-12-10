"use client";

/**
 * Previous and Next buttons, the shown range, "page X of Y" and a per-page dropdown (task M3-A3,
 * T-260).
 *
 * Needed because search returns one page of leads at a time (offset paging, as the API defines
 * it) and BD wants to choose how many rows to see. Holds no rule; the screen supplies the offset,
 * page size and total and decides what a click or a size change does (a size change goes back to page 1).
 */
import styles from "@/components/search/search.module.css";
import Button from "@/components/ui/Button";
import Select from "@/components/ui/Select";
import { PAGE_SIZE_OPTIONS, pageCount } from "@/lib/search/format";

/** Renders the pager; each button disables at its end. */
export default function Pagination({
  offset,
  total,
  pageSize,
  onOffsetChange,
  onPageSizeChange,
}: Readonly<{
  offset: number;
  total: number;
  pageSize: number;
  onOffsetChange: (next: number) => void;
  onPageSizeChange: (next: number) => void;
}>) {
  const page = Math.floor(offset / pageSize) + 1;
  // The range on screen, for example "1–100 of 7,749" (T-210, T-260).
  const first = total === 0 ? 0 : offset + 1;
  const last = Math.min(offset + pageSize, total);
  return (
    <nav className={styles.pager} aria-label="Pages">
      <span className={styles.total} aria-live="polite">
        {first.toLocaleString("en-US")}–{last.toLocaleString("en-US")} of{" "}
        {total.toLocaleString("en-US")} leads · Page {page} of {pageCount(total, pageSize)}
      </span>
      <div className={styles.pagerButtons}>
        <Select
          label="Per page"
          value={pageSize}
          onChange={(e) => onPageSizeChange(Number(e.target.value))}
        >
          {PAGE_SIZE_OPTIONS.map((size) => (
            <option key={size} value={size}>
              {size}
            </option>
          ))}
        </Select>
        <Button
          disabled={offset === 0}
          disabledReason="You are on the first page"
          onClick={() => onOffsetChange(Math.max(0, offset - pageSize))}
        >
          Previous
        </Button>
        <Button
          disabled={offset + pageSize >= total}
          disabledReason="You are on the last page"
          onClick={() => onOffsetChange(offset + pageSize)}
        >
          Next
        </Button>
      </div>
    </nav>
  );
}
