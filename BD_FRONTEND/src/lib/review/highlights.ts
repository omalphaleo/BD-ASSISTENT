/**
 * Turns the spans the server's nine checks flagged into highlighted text segments (T-343).
 *
 * Needed so the Draft Review screen can mark the exact offending text in the preview and the
 * editor instead of only listing a message; EmailCard and HighlightedText render the segments.
 * Pure functions only, so the rules (which spans are shown, how overlaps resolve, when an edit
 * clears a highlight) are unit-tested without a browser. No business rules live here: the
 * server decides what is wrong, this file only locates and draws it.
 */
import type {
  CheckResultResponse,
  CheckSpanResponse,
  ValidatorCheck,
} from "@/lib/api/types.gen";
import { CHECK_LABELS } from "@/lib/review/review";

/** One flagged span as the API returns it. */
export type CheckSpan = CheckSpanResponse;

/** The spans of one check result; empty when the server sent none. */
function spansOf(result: CheckResultResponse): readonly CheckSpan[] {
  // An ignored check no longer marks the text (T-347); restoring it brings the highlights back.
  if (result.ignored) return [];
  return result.spans ?? [];
}

/** Which email text a highlight belongs to. */
export type HighlightField = CheckSpan["field"];

/** A flagged range of one text, with the check that flagged it. */
export interface Highlight {
  start: number;
  end: number;
  check: ValidatorCheck;
  severity: CheckSpan["severity"];
}

/** A run of text, highlighted when `highlight` is set. */
export interface Segment {
  text: string;
  highlight?: Highlight;
}

/** The nine checks in the order the server runs and numbers them. */
export const CHECK_ORDER: readonly ValidatorCheck[] = [
  "required_sections",
  "length_limits",
  "no_placeholders",
  "lead_identity",
  "supported_claims",
  "offerings_and_banned_phrases",
  "no_links_or_attachments",
  "formatting",
  "opt_out_and_eligibility",
];

/** The 1-based number of a check ("Check #3"), or 0 for one this build does not know. */
export function checkNumber(check: ValidatorCheck): number {
  return CHECK_ORDER.indexOf(check) + 1;
}

/** The tooltip of a highlight, for example "Check #3: No leftover placeholders · Blocks approval". */
export function highlightTip(
  check: ValidatorCheck,
  severity: CheckSpan["severity"],
): string {
  const effect = severity === "hard_block" ? "Blocks approval" : "Warning";
  return `Check #${checkNumber(check)}: ${CHECK_LABELS[check] ?? check} · ${effect}`;
}

/** True when the check has at least one span, so its row in the Checks panel can jump to it. */
export function hasSpans(check: CheckResultResponse): boolean {
  return spansOf(check).length > 0;
}

/** The AI-written texts before and after the rep's unsaved edits. */
export interface EditorTexts {
  saved: readonly string[];
  editing: readonly string[];
}

/**
 * Whether a span is still current given the rep's unsaved edits.
 *
 * Real-time re-evaluation (T-343): the server re-checks only on Save, so as soon as the rep
 * edits the flagged text away, the highlight disappears here. Only text the rep can edit can be
 * cleared: a span on fixed wording (a wrong greeting name) is not in any AI section, so it stays.
 * Pass `undefined` for the saved view.
 */
export function isSpanCurrent(
  span: CheckSpan,
  texts: EditorTexts | undefined,
): boolean {
  if (texts === undefined) return true;
  const contains = (text: string) => text.includes(span.matched_text);
  return !texts.saved.some(contains) || texts.editing.some(contains);
}

/** Candidate highlights of one field from every check, keeping only spans for that field. */
function candidates(
  checks: readonly CheckResultResponse[],
  field: HighlightField,
): { check: ValidatorCheck; span: CheckSpan }[] {
  return checks.flatMap((result) =>
    spansOf(result)
      .filter((span) => span.field === field)
      .map((span) => ({ check: result.check, span })),
  );
}

/**
 * Splits `text` into plain and highlighted segments.
 *
 * Overlapping ranges are resolved so nothing is drawn twice: hard blocks win over warnings,
 * then the earlier start wins, and a lost range is dropped whole.
 */
export function layoutSegments(
  text: string,
  found: readonly Highlight[],
): Segment[] {
  const ranked = [...found].sort(
    (a, b) =>
      Number(b.severity === "hard_block") -
        Number(a.severity === "hard_block") || a.start - b.start,
  );
  const kept: Highlight[] = [];
  for (const item of ranked) {
    if (!kept.some((other) => item.start < other.end && other.start < item.end))
      kept.push(item);
  }
  kept.sort((a, b) => a.start - b.start);
  const segments: Segment[] = [];
  let cursor = 0;
  for (const item of kept) {
    if (item.start > cursor)
      segments.push({ text: text.slice(cursor, item.start) });
    segments.push({ text: text.slice(item.start, item.end), highlight: item });
    cursor = item.end;
  }
  if (cursor < text.length) segments.push({ text: text.slice(cursor) });
  return segments.length > 0 ? segments : [{ text }];
}

/**
 * Segments of an email's subject or body from the stored offsets (the saved preview).
 *
 * A span whose offsets no longer match the text (the text changed since the check ran) is
 * skipped rather than drawn in the wrong place; `texts` clears spans the rep edited away.
 */
export function segmentsByOffsets(
  text: string,
  field: HighlightField,
  checks: readonly CheckResultResponse[],
  texts?: EditorTexts,
): Segment[] {
  const found: Highlight[] = candidates(checks, field)
    .filter(
      ({ span }) =>
        text.slice(span.start, span.end) === span.matched_text &&
        isSpanCurrent(span, texts),
    )
    .map(({ check, span }) => ({
      start: span.start,
      end: span.end,
      check,
      severity: span.severity,
    }));
  return layoutSegments(text, found);
}

/**
 * Segments of one editor field, found by searching for each flagged text.
 *
 * The editor shows one AI section at a time, so the body offsets do not apply; every occurrence
 * of a flagged text is marked instead. Because it searches the live value, editing the flagged
 * text away clears its highlight immediately. `field` picks which spans apply to this box:
 * the subject box takes "subject" spans, the other section boxes take "body" spans.
 */
export function segmentsBySearch(
  text: string,
  field: HighlightField,
  checks: readonly CheckResultResponse[],
): Segment[] {
  const found: Highlight[] = [];
  for (const { check, span } of candidates(checks, field)) {
    if (!span.matched_text) continue;
    let from = text.indexOf(span.matched_text);
    while (from >= 0) {
      found.push({
        start: from,
        end: from + span.matched_text.length,
        check,
        severity: span.severity,
      });
      from = text.indexOf(span.matched_text, from + span.matched_text.length);
    }
  }
  return layoutSegments(text, found);
}
