"use client";

/**
 * The shared DataTable: one table for every list in the app.
 *
 * Needed so lists share a header style, a sticky header, numbers right-aligned, whole-row links
 * that work by keyboard (the first cell holds a real link; the row is clickable through it),
 * truncated cells with a tooltip that also opens on focus, sortable headers (`aria-sort`), a count
 * and pagination (count, First, Previous, a page-number box, Next, Last and rows per page; or, with
 * `variant: "numbered"`, "Showing X–Y of N", Rows per page and numbered page buttons). It has
 * no card around it and its height follows its rows (it scrolls only past 70% of the window). A
 * column can be pinned to the left while the table scrolls sideways (`stickyLeft`), a row can take a
 * status tint (`rowClassName`) and the header cell can hold a control such as a select-all
 * checkbox (`headerContent`), and `groupBy` adds one full-width label row before each run of rows
 * that share a group key (rows must already be in group order). It holds no rule: sorting and paging are requested from the caller.
 */
import Link from "next/link";
import { Fragment, useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";

import Button from "@/components/ui/Button";
import EmptyState from "@/components/ui/EmptyState";
import Select from "@/components/ui/Select";
import Skeleton from "@/components/ui/Skeleton";
import TruncatedText from "@/components/ui/TruncatedText";
import styles from "@/components/ui/ui.module.css";

export type SortState = Readonly<{ key: string; direction: "asc" | "desc" }>;

export type Column<Row> = Readonly<{
  key: string;
  header: string;
  /** Cell content. */
  cell: (row: Row) => ReactNode;
  /** "right" for numbers, so digits line up. */
  align?: "left" | "right";
  /** Makes the header a button that calls `onSortChange(key)`. */
  sortable?: boolean;
  /** Plain text to show on one line with an ellipsis and a tooltip, instead of `cell`. */
  truncateText?: (row: Row) => string;
  /** CSS width of the column, for example "12rem". A pinned column needs a pixel width ("44px"). */
  width?: string;
  /** Pins the column to the left edge while the table scrolls sideways (pixel `width` required). */
  stickyLeft?: boolean;
  /** Replaces the header text with a control (for example a select-all checkbox); `header` stays the name. */
  headerContent?: ReactNode;
}>;

export type Pagination = Readonly<{
  /** First page is 1. */
  page: number;
  pageSize: number;
  total: number;
  onPageChange: (page: number) => void;
  /** With `onPageSizeChange`, adds a "Per page" dropdown. */
  pageSizeOptions?: readonly number[];
  onPageSizeChange?: (pageSize: number) => void;
  /**
   * "numbered" draws the footer as "Showing X–Y of N", a "Rows per page" select and numbered page
   * buttons (previous, 1 … 4 5 6 … last, next) instead of First / Previous / page box / Next / Last.
   */
  variant?: "numbered";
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

type Props<Row> = Readonly<{
  /** Names the table for screen readers (not shown). */
  caption: string;
  columns: readonly Column<Row>[];
  rows: readonly Row[];
  rowId: (row: Row) => string;
  /** Turns the first column of each row into a link and the whole row into a click target. */
  rowHref?: (row: Row) => string | undefined;
  sort?: SortState | null;
  onSortChange?: (key: string) => void;
  /** Singular and plural noun for the count line, for example ["lead", "leads"]. */
  noun?: readonly [string, string];
  pagination?: Pagination;
  loading?: boolean;
  /** Shown instead of the rows when there are none; use a "nothing yet" or "no matches" state. */
  empty?: ReactNode;
  /** Extra class names for a row, for a status tint (see `toneRowClass` in lib/status.ts). */
  rowClassName?: (row: Row) => string | undefined;
  /** Inserts a group row before each run of rows with the same key; `label` gets the key and run size. */
  /** Hides the count line when the page shows the count itself (for example in its toolbar). */
  hideCount?: boolean;
  /** Fills the height its parent gives it (the rows scroll, the header and pager stay put) on window-fit screens. */
  fill?: boolean;
  groupBy?: Readonly<{ key: (row: Row) => string; label: (key: string, count: number) => ReactNode }>;
}>;

/** Left offsets of the pinned columns: each one sits after the widths of the pinned ones before it. */
function stickyOffsets<Row>(columns: readonly Column<Row>[]): Map<string, number> {
  const offsets = new Map<string, number>();
  let left = 0;
  for (const column of columns) {
    if (!column.stickyLeft) continue;
    offsets.set(column.key, left);
    left += Number.parseInt(column.width ?? "0", 10);
  }
  return offsets;
}

/** The "Page [n] of M" box: typed numbers apply on Enter or when leaving the box. */
function PageJump({
  page,
  pageCount,
  onPageChange,
}: Readonly<{ page: number; pageCount: number; onPageChange: (page: number) => void }>) {
  const [typed, setTyped] = useState<string | null>(null);

  function commit() {
    const wanted = Number(typed);
    setTyped(null);
    if (Number.isInteger(wanted) && wanted >= 1 && wanted <= pageCount && wanted !== page) {
      onPageChange(wanted);
    }
  }

  return (
    <span className={styles.pageJump}>
      <label htmlFor="data-table-page">Page</label>
      <input
        id="data-table-page"
        className={styles.pageInput}
        type="number"
        min={1}
        max={pageCount}
        value={typed ?? page}
        onChange={(event) => setTyped(event.target.value)}
        onBlur={commit}
        onKeyDown={(event) => {
          if (event.key === "Enter") commit();
        }}
      />
      <span>of {pageCount.toLocaleString("en-US")}</span>
    </span>
  );
}

/** Renders the count line, the table and the pager. */
export default function DataTable<Row>({
  caption,
  columns,
  rows,
  rowId,
  rowHref,
  sort,
  onSortChange,
  noun = ["item", "items"],
  pagination,
  loading = false,
  empty,
  rowClassName,
  groupBy,
  hideCount = false,
  fill = false,
}: Props<Row>) {
  // A new page, filter or sort starts at the top left of the table.
  const scrollRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const box = scrollRef.current;
    if (box) {
      box.scrollTop = 0;
      box.scrollLeft = 0;
    }
  }, [rows]);
  if (loading) return <Skeleton label="Loading…" lines={8} />;
  const total = pagination?.total ?? rows.length;
  const pageCount = pagination ? Math.max(1, Math.ceil(pagination.total / pagination.pageSize)) : 1;
  const offsets = stickyOffsets(columns);
  // With pixel widths on every column the layout is fixed, so columns keep their size and the
  // table scrolls sideways instead of squeezing; pinned columns then stay in view.
  const pixelWidths = columns.map((column) => Number.parseInt(column.width ?? "", 10));
  const fixedWidth = pixelWidths.every((value, index) => Number.isFinite(value) && columns[index].width?.endsWith("px"))
    ? pixelWidths.reduce((sum, value) => sum + value, 0)
    : null;
  const stickyStyle = (column: Column<Row>): CSSProperties | undefined =>
    column.stickyLeft ? { left: offsets.get(column.key) } : undefined;
  const lastPinned = [...columns].reverse().find((column) => column.stickyLeft)?.key;

  return (
    <div className={fill ? `${styles.tableBlock} ${styles.tableBlockFill}` : styles.tableBlock}>
      {!hideCount && (
        <p className={styles.tableCount} aria-live="polite">
          {total.toLocaleString("en-US")} {total === 1 ? noun[0] : noun[1]}
        </p>
      )}
      {rows.length === 0 ? (
        (empty ?? <EmptyState title="Nothing to show" />)
      ) : (
        <div className={styles.tableScroll} ref={scrollRef}>
          <table
            className={styles.table}
            style={fixedWidth ? { tableLayout: "fixed", width: fixedWidth, minWidth: "100%" } : undefined}
          >
            <caption className="visually-hidden">{caption}</caption>
            {fixedWidth && (
              <colgroup>
                {columns.map((column) => (
                  <col key={column.key} style={{ width: column.width }} />
                ))}
              </colgroup>
            )}
            <thead>
              <tr>
                {columns.map((column) => {
                  const active = sort?.key === column.key ? sort : null;
                  return (
                    <th
                      key={column.key}
                      scope="col"
                      style={{
                        ...(column.width && !fixedWidth ? { width: column.width } : {}),
                        ...stickyStyle(column),
                      }}
                      className={[
                        column.align === "right" ? styles.alignRight : "",
                        column.stickyLeft ? styles.stickyCol : "",
                        column.key === lastPinned ? styles.stickyEdge : "",
                      ]
                        .filter(Boolean)
                        .join(" ") || undefined}
                      aria-sort={
                        active ? (active.direction === "asc" ? "ascending" : "descending") : undefined
                      }
                    >
                      {column.sortable && onSortChange ? (
                        <button
                          type="button"
                          className={styles.sortButton}
                          onClick={() => onSortChange(column.key)}
                        >
                          {column.header}
                          <span aria-hidden="true">
                            {active ? (active.direction === "asc" ? " ▲" : " ▼") : " ↕"}
                          </span>
                        </button>
                      ) : (
                        (column.headerContent ?? column.header)
                      )}
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, rowIndex) => {
                const href = rowHref?.(row);
                const groupKey = groupBy?.key(row);
                // A new run of rows starts here: add its label row first (rows arrive in group order).
                const startsGroup =
                  groupBy !== undefined && (rowIndex === 0 || groupBy.key(rows[rowIndex - 1]) !== groupKey);
                const groupSize = startsGroup ? rows.filter((other) => groupBy.key(other) === groupKey).length : 0;
                return (
                  <Fragment key={rowId(row)}>
                  {startsGroup && groupKey !== undefined && (
                    <tr className={styles.groupRow}>
                      <th scope="rowgroup" colSpan={columns.length}>
                        {groupBy.label(groupKey, groupSize)}
                      </th>
                    </tr>
                  )}
                  <tr
                    className={[href ? styles.rowLinked : "", rowClassName?.(row) ?? ""].filter(Boolean).join(" ") || undefined}
                  >
                    {columns.map((column, index) => {
                      const content = column.truncateText ? (
                        <TruncatedText text={column.truncateText(row)} />
                      ) : (
                        column.cell(row)
                      );
                      return (
                        <td
                          key={column.key}
                          style={stickyStyle(column)}
                          className={[
                            column.align === "right" ? styles.alignRight : "",
                            column.stickyLeft ? styles.stickyCol : "",
                            column.key === lastPinned ? styles.stickyEdge : "",
                          ]
                            .filter(Boolean)
                            .join(" ") || undefined}
                        >
                          {href && index === 0 ? (
                            <Link href={href} className={styles.rowLink}>
                              {content}
                            </Link>
                          ) : (
                            content
                          )}
                        </td>
                      );
                    })}
                  </tr>
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {pagination && pagination.total > 0 && pagination.variant === "numbered" && (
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
      )}
      {pagination && pagination.total > 0 && pagination.variant !== "numbered" && (
        <nav className={styles.pager} aria-label="Pagination">
          <span>
            {((pagination.page - 1) * pagination.pageSize + 1).toLocaleString("en-US")}–
            {Math.min(pagination.page * pagination.pageSize, pagination.total).toLocaleString("en-US")} of{" "}
            {pagination.total.toLocaleString("en-US")}
          </span>
          <Button
            size="sm"
            disabled={pagination.page <= 1}
            disabledReason="You are on the first page"
            onClick={() => pagination.onPageChange(1)}
          >
            First
          </Button>
          <Button
            size="sm"
            disabled={pagination.page <= 1}
            disabledReason="You are on the first page"
            onClick={() => pagination.onPageChange(pagination.page - 1)}
          >
            Previous
          </Button>
          <PageJump page={pagination.page} pageCount={pageCount} onPageChange={pagination.onPageChange} />
          <Button
            size="sm"
            disabled={pagination.page >= pageCount}
            disabledReason="You are on the last page"
            onClick={() => pagination.onPageChange(pagination.page + 1)}
          >
            Next
          </Button>
          <Button
            size="sm"
            disabled={pagination.page >= pageCount}
            disabledReason="You are on the last page"
            onClick={() => pagination.onPageChange(pageCount)}
          >
            Last
          </Button>
          {pagination.pageSizeOptions && pagination.onPageSizeChange && (
            <Select
              label="Per page"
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
        </nav>
      )}
    </div>
  );
}
