"use client";

/**
 * Compact, scrollable table of the first previewed rows (task T-176).
 *
 * Needed because a mapped file can have 70+ columns and fields like keywords or technologies hold
 * hundreds of characters. The table scrolls inside its own bordered box (the page never scrolls
 * sideways), keeps the header and the Row and first-name columns visible, shows each cell on one
 * line, and expands a long cell inline on click. It only displays what the server returned.
 */
import { useState } from "react";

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

/** One data cell; long values start collapsed and toggle open inline. */
function PreviewCell({ field, text }: Readonly<{ field: string; text: string }>) {
  const [open, setOpen] = useState(false);
  const kind = cellKind(field, text);

  if (kind === "plain") return <>{text}</>;

  const items = kind === "list" ? splitItems(text) : [];
  const hidden = items.length - VISIBLE_TAGS;
  const toggleLabel =
    kind === "list" ? (open ? "Show less" : `+${hidden} more`) : open ? "Show less" : "View all";

  return (
    <div className={open ? "preview-cell preview-cell-open" : "preview-cell"}>
      {kind === "list" ? (
        <span className="preview-tags">
          {(open ? items : items.slice(0, VISIBLE_TAGS)).map((item) => (
            <span className="badge" key={item}>
              {item}
            </span>
          ))}
        </span>
      ) : (
        <span className="preview-text" title={text}>
          {text}
        </span>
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

  return (
    <>
      <div className="segmented" role="group" aria-label="Columns shown">
        {(Object.keys(FILTER_LABELS) as ColumnFilter[]).map((option) => (
          <button
            key={option}
            type="button"
            aria-pressed={filter === option}
            onClick={() => setFilter(option)}
          >
            {FILTER_LABELS[option]}
          </button>
        ))}
      </div>
      <p className="muted">
        {shown.length} of {keys.length} mapped fields shown. Columns set to Ignore are not part of
        the preview.
      </p>
      <div className="preview-scroll">
        <table className="preview-table">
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
                  {key}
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
