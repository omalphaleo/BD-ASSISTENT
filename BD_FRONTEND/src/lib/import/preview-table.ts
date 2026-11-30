/**
 * Display helpers for the import preview table (task T-176).
 *
 * Needed so the preview stays compact: long multi-value cells (keywords, technologies) become a
 * few tags plus "+N more", and reps can switch between the core lead fields and every mapped
 * field. Pure presentation: values and warnings come from the server unchanged.
 */

export type ColumnFilter = "core" | "mapped";

/** Fields a rep needs to recognise a lead at a glance (D-068 preview), in display order. */
export const CORE_FIELD_KEYS: readonly string[] = [
  "first_name",
  "last_name",
  "title",
  "company_name",
  "email",
  "phone_work_direct",
  "phone_mobile",
  "phone_corporate",
  "company_phone",
  "city",
  "state",
  "country",
];

/** Fields whose value is a list separated by commas or semicolons. */
const LIST_FIELD_KEYS: ReadonlySet<string> = new Set(["keywords", "technologies", "lists"]);

/** A text value longer than this is truncated with a "View all" toggle. */
export const LONG_TEXT_LIMIT = 40;
/** Tags shown before "+N more". */
export const VISIBLE_TAGS = 3;

/** Keys to show for a filter: core keeps only the core fields that are present, in core order. */
export function visibleKeys(allKeys: readonly string[], filter: ColumnFilter): string[] {
  if (filter === "mapped") return [...allKeys];
  const present = new Set(allKeys);
  return CORE_FIELD_KEYS.filter((key) => present.has(key));
}

/** The cell as text ("" for null or missing). */
export function cellText(value: string | number | boolean | null | undefined): string {
  return value === null || value === undefined ? "" : String(value);
}

/** Splits a list value into trimmed, non-empty items. */
export function splitItems(text: string): string[] {
  return text
    .split(/[,;]/)
    .map((item) => item.trim())
    .filter(Boolean);
}

/** How a cell is drawn: plain, a list of tags, or truncated long text. */
export type CellKind = "plain" | "list" | "long";

/** Decides the kind: list fields with several items are tags; other long text is truncated. */
export function cellKind(key: string, text: string): CellKind {
  if (LIST_FIELD_KEYS.has(key) && splitItems(text).length > 1) return "list";
  if (text.length > LONG_TEXT_LIMIT) return "long";
  return "plain";
}
