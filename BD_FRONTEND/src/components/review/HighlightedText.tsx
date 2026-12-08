"use client";

/**
 * Text with the spans flagged by the automatic checks highlighted (T-343).
 *
 * Needed by EmailCard: the preview (subject and body) and the editor boxes show the exact
 * offending text in red (hard block) or amber (warning). `HighlightedText` is the read-only
 * preview with a hover/click tooltip naming the check; `HighlightedTextarea` is an editable box
 * whose highlights follow the text as the rep types. Text is rendered as React text nodes, so
 * email content can never run as HTML.
 */
import { useRef } from "react";

import { highlightTip, type Segment } from "@/lib/review/highlights";

/** Marks one segment; plain segments render as bare text. */
function renderSegment(
  segment: Segment,
  index: number,
  onSelect?: (check: string) => void,
) {
  const item = segment.highlight;
  if (!item) return segment.text;
  const tip = highlightTip(item.check, item.severity);
  const className = `hl ${item.severity === "hard_block" ? "hl-hard" : "hl-warn"}`;
  if (!onSelect) {
    // Editor backdrop: sits under the textarea, so it is drawn but not interactive.
    return (
      <mark key={index} className={className} data-hl-check={item.check}>
        {segment.text}
      </mark>
    );
  }
  return (
    <mark
      key={index}
      className={`${className} hl-interactive`}
      data-hl-check={item.check}
      data-tip={tip}
      tabIndex={0}
      role="button"
      aria-label={`${tip}: ${segment.text}`}
      onClick={() => onSelect(item.check)}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onSelect(item.check);
        }
      }}
    >
      {segment.text}
    </mark>
  );
}

/** Read-only text (inline) with interactive highlights; clicking one selects its check. */
export default function HighlightedText({
  segments,
  onSelect,
}: Readonly<{
  segments: readonly Segment[];
  onSelect: (check: string) => void;
}>) {
  return (
    <>
      {segments.map((segment, index) =>
        renderSegment(segment, index, onSelect),
      )}
    </>
  );
}

/**
 * An editable text box with the flagged text highlighted behind the typed text.
 *
 * The textarea is transparent and sits over a mirror of its own text that carries the
 * highlights, so the two scroll and wrap identically (see `.hl-field` in globals.css).
 */
export function HighlightedTextarea({
  value,
  segments,
  rows,
  onChange,
}: Readonly<{
  value: string;
  segments: readonly Segment[];
  rows: number;
  onChange: (value: string) => void;
}>) {
  const mirrorRef = useRef<HTMLDivElement>(null);
  return (
    <div className="hl-field">
      <div className="hl-mirror" ref={mirrorRef} aria-hidden="true">
        {segments.map((segment, index) => renderSegment(segment, index))}
        {/* A trailing newline is collapsed by the browser; this keeps the last line's height. */}
        {"\n"}
      </div>
      <textarea
        rows={rows}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onScroll={(event) => {
          if (mirrorRef.current)
            mirrorRef.current.scrollTop = event.currentTarget.scrollTop;
        }}
      />
    </div>
  );
}
