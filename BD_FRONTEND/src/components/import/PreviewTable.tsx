"use client";

/**
 * Compact, scrollable table of the first previewed rows (task T-176).
 *
 * Needed because a mapped file can have 70+ columns and fields like keywords or technologies hold
 * hundreds of characters. The table fills its card (email and company name get the wider share),
 * and scrolls inside its own bordered box once the columns reach their minimum (the page never
 * scrolls sideways). The header and the Row and first-name columns stay visible, each cell is one
 * line, cut text shows in full on hover or keyboard focus, and a long cell expands inline on
 * click. It only displays what the server returned.
 */
import Tabs from "@/components/ui/Tabs";
import { useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";

import type { PreviewRowResponse } from "@/lib/api/types.gen";
import { warningText } from "@/lib/import/messages";
import {
  cellKind,
  cellText,
  splitItems,
  visibleKeys,
  VISIBLE_TAGS,
  type ColumnFilter,
} from "@/lib/import/preview-table";

type Props = Readonly<{ rows: PreviewRowResponse[]; keys: string[] }>;

const FILTER_LABELS: Record<ColumnFilter, string> = {
  core: "Core lead fields",
  mapped: "Mapped fields",
};
// The first name stays visible next to the Row number while scrolling sideways.
const STICKY_KEY = "first_name";
// Share of the width per column; a column not listed counts as 1 (T-678).
const COLUMN_WEIGHTS: Readonly<Record<string, number>> = { email: 1.75, company_name: 1.75 };
const columnWeight = (key: string) => COLUMN_WEIGHTS[key] ?? 1;

/**
 * One line of content that is cut with "..." when its column is too narrow. Only while cut does it
 * get a tooltip and a tab stop; on keyboard focus it wraps (CSS), so the whole value can be read.
 */
function Clipped({
  text,
  className = "preview-text",
  children,
}: Readonly<{ text: string; className?: string; children?: ReactNode }>) {
  const ref = useRef<HTMLSpanElement>(null);
  const [clipped, setClipped] = useState(false);

  // Measured before paint, as TruncatedText does, so cut text never shows without its tooltip.
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return;
    const measure = () => {
      // While focused the text is wrapped, so measuring then would drop the tab stop.
      if (document.activeElement !== element) setClipped(element.scrollWidth > element.clientWidth);
    };
    measure();
    // Follows window resizes, the side menu and column changes. jsdom has no ResizeObserver.
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [text]);

  return (
    <span
      ref={ref}
      className={className}
      title={clipped ? text : undefined}
      tabIndex={clipped ? 0 : undefined}
    >
      {children ?? text}
    </span>
  );
}

/** One data cell; long values start collapsed and toggle open inline. */
function PreviewCell({ field, text }: Readonly<{ field: string; text: string }>) {
  const [open, setOpen] = useState(false);
  const kind = cellKind(field, text);

  if (kind === "plain") return <Clipped text={text} />;

  const items = kind === "list" ? splitItems(text) : [];
  const hidden = items.length - VISIBLE_TAGS;
  const toggleLabel =
    kind === "list" ? (open ? "Show less" : `+${hidden} more`) : open ? "Show less" : "View all";

  return (
    <div className={open ? "preview-cell preview-cell-open" : "preview-cell"}>
      {kind === "list" ? (
        <Clipped className="preview-tags" text={items.join(", ")}>
          {(open ? items : items.slice(0, VISIBLE_TAGS)).map((item) => (
            <span className="badge" key={item}>
              {item}
            </span>
          ))}
        </Clipped>
      ) : (
        <Clipped text={text} />
      )}
      {(kind === "long" || hidden > 0) && (
        <button
          type="button"
          className="preview-toggle"
          aria-expanded={open}
          onClick={() => setOpen((value) => !value)}
        >
          {toggleLabel}
        </button>
      )}
    </div>
  );
}

/** Renders the column filter and the bounded table. */
export default function PreviewTable({ rows, keys }: Props) {
  const [filter, setFilter] = useState<ColumnFilter>("core");
  const shown = visibleKeys(keys, filter);
  const totalWeight = shown.reduce((sum, key) => sum + columnWeight(key), 0);

  return (
    <>
      <Tabs
        variant="pressed"
        label="Columns shown"
        activeId={filter}
        tabs={(Object.keys(FILTER_LABELS) as ColumnFilter[]).map((option) => ({
          id: option,
          label: FILTER_LABELS[option],
        }))}
        onSelect={(id) => setFilter(id as ColumnFilter)}
      />
      <p className="muted">
        {shown.length} of {keys.length} mapped fields shown. Columns set to Ignore are not part of
        the preview.
      </p>
      <div className="preview-scroll">
        {/* --preview-units sets the narrowest the table may get before it scrolls. */}
        <table className="preview-table" style={{ "--preview-units": totalWeight } as CSSProperties}>
          <colgroup>
            <col className="preview-col-row" />
            {shown.map((key) => (
              <col key={key} style={{ width: `${(columnWeight(key) / totalWeight) * 100}%` }} />
            ))}
          </colgroup>
          <thead>
            <tr>
              <th scope="col" className="sticky-row">
                Row
              </th>
              {shown.map((key) => (
                <th
                  scope="col"
                  key={key}
                  className={key === STICKY_KEY ? "sticky-name" : undefined}
                >
                  <Clipped text={key} />
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.row_number}>
                <th scope="row" className="sticky-row">
                  {row.row_number}
                </th>
                {shown.map((key) => {
                  const warning = row.warnings.find((w) => w.field === key);
                  return (
                    <td key={key} className={key === STICKY_KEY ? "sticky-name" : undefined}>
                      <PreviewCell field={key} text={cellText(row.values[key])} />
                      {warning && <mark> {warningText(warning.code)}</mark>}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
