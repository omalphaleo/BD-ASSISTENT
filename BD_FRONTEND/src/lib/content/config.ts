/**
 * Display and form helpers for the voice, profile and structure screens (task M4-A5).
 *
 * Needed so field labels, the banned-word list conversion, "send only what changed" request
 * bodies and the wording of version snapshots live in one tested place instead of inside the
 * components. Presentation only: the server decides who may edit, which placeholders fixed
 * text may hold, that the footer keeps its unsubscribe line and every length rule (D-112), so
 * nothing here checks a role or a content rule.
 */
import type { EmailStructureStep, SectionResponse } from "@/lib/content/api";

/** The five guidance texts every size and industry profile holds (D-085), in display order. */
export const PROFILE_FIELDS = [
  { name: "pain_points", label: "Typical pain points" },
  { name: "offerings", label: "Offerings to lead with" },
  { name: "tone", label: "Tone and formality" },
  { name: "avoid", label: "Things to avoid" },
  { name: "example_phrases", label: "Example phrases" },
] as const;

/** The three texts of the global voice (the banned words are edited separately). */
export const VOICE_FIELDS = [
  { name: "company_description", label: "Company description" },
  { name: "differentiator", label: "Differentiator" },
  { name: "tone", label: "Tone" },
] as const;

/** The label of the banned-words box (its text is one entry per line). */
export const BANNED_WORDS_LABEL = "Banned words and phrases";

/** Readable names for the three email steps. */
export const STEP_LABELS: Record<EmailStructureStep, string> = {
  first_email: "First email",
  follow_up_1: "Follow-up 1",
  follow_up_2: "Follow-up 2",
};

/** Readable names for who writes a section (D-084). */
export const KIND_LABELS: Record<SectionResponse["kind"], string> = {
  fixed: "Default",
  ai: "AI-written",
};

/** Turns a section's stable name (`call_to_action`) into words (`call to action`). */
export function sectionLabel(name: string): string {
  return name.replaceAll("_", " ");
}

/**
 * Splits the banned-words box into a clean list: one word or phrase per line or comma, trimmed,
 * empty entries dropped, repeats (ignoring case) kept once.
 */
export function parseBannedWords(text: string): string[] {
  const seen = new Set<string>();
  const words: string[] = [];
  for (const piece of text.split(/[\n,]/)) {
    const word = piece.trim();
    if (word === "" || seen.has(word.toLowerCase())) continue;
    seen.add(word.toLowerCase());
    words.push(word);
  }
  return words;
}

/** Shows a banned-word list in the box, one entry per line. */
export function formatBannedWords(words: readonly string[]): string {
  return words.join("\n");
}

/**
 * Returns only the fields of `draft` that differ from `original`.
 *
 * The update endpoints reject an empty request and treat a missing field as "unchanged", so
 * sending only what changed keeps every request meaningful. Compared by value, so lists work.
 */
export function changedFields<T extends Record<string, unknown>>(
  original: T,
  draft: T,
): Partial<T> {
  const changes: Partial<T> = {};
  for (const key of Object.keys(draft) as Array<keyof T>) {
    if (JSON.stringify(original[key]) !== JSON.stringify(draft[key])) {
      changes[key] = draft[key];
    }
  }
  return changes;
}

/** Result of reading a word or character limit typed by the admin. */
export type LimitInput = { kind: "empty" } | { kind: "invalid" } | { kind: "value"; value: number };

/** Reads a limit box: blank means "leave as it is"; otherwise a whole number above zero. */
export function parseLimit(text: string): LimitInput {
  const trimmed = text.trim();
  if (trimmed === "") return { kind: "empty" };
  if (!/^\d+$/.test(trimmed)) return { kind: "invalid" };
  const value = Number(trimmed);
  return value > 0 ? { kind: "value", value } : { kind: "invalid" };
}

import { formatDateTimeIST } from "@/lib/datetime";
/** Formats a server timestamp as "YYYY-MM-DD HH:MM IST", or a dash when missing or invalid. */
export function formatDateTime(iso: string | null | undefined): string {
  return formatDateTimeIST(iso);
}

/** Shows one value of a version snapshot as readable text (snapshots hold mixed JSON). */
export function formatSnapshotValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  if (Array.isArray(value)) {
    return value.length === 0 ? "—" : value.map(formatSnapshotValue).join("; ");
  }
  const record = value as Record<string, unknown>;
  // A structure snapshot lists its sections as {name, content, ...}.
  if (typeof record.name === "string" && "content" in record) {
    return `${sectionLabel(record.name)}: ${formatSnapshotValue(record.content)}`;
  }
  return Object.entries(record)
    .map(([key, entry]) => `${key}: ${formatSnapshotValue(entry)}`)
    .join(", ");
}

/** Snapshot fields that identify the setting (or are fixed) and never belong in a history row. */
const HISTORY_HIDDEN_FIELDS = new Set(["key", "step", "name", "min_employees", "max_employees"]);

/** One changed field of a version, ready to show: its label and new value (never empty). */
export type VersionChange = Readonly<{ label: string; value: string }>;

/** One table row of the history: version, time and what that version changed. */
export type VersionRow = Readonly<{
  number: number;
  createdAt: string;
  changes: readonly VersionChange[];
}>;

type VersionLike = Readonly<{
  version_number: number;
  created_at: string;
  snapshot: Readonly<Record<string, unknown>>;
}>;

/**
 * Turns a newest-first version list into table rows that show only what each version changed.
 *
 * A field counts as changed when its value differs from the next older version; the oldest
 * version lists every field that has a value. Empty values and fixed identity fields (key, name,
 * employee range) are left out, so a version never shows a wall of dashes.
 */
export function buildVersionRows(versions: readonly VersionLike[]): VersionRow[] {
  return versions.map((version, index) => {
    const older = versions[index + 1]?.snapshot;
    const changes: VersionChange[] = [];
    for (const [field, value] of Object.entries(version.snapshot)) {
      if (HISTORY_HIDDEN_FIELDS.has(field)) continue;
      const unchanged = older !== undefined && JSON.stringify(older[field]) === JSON.stringify(value);
      const shown = formatSnapshotValue(value);
      if (unchanged || shown === "—") continue;
      changes.push({ label: field.replaceAll("_", " "), value: shown });
    }
    return { number: version.version_number, createdAt: version.created_at, changes };
  });
}

/**
 * The placeholders an admin may write in a fixed section's text, with what each stands for
 * (T-526). The server owns the real list and refuses unknown ones; this only explains them.
 */
export const FIXED_TEXT_PLACEHOLDERS: readonly { token: string; meaning: string }[] = [
  { token: "{first_name}", meaning: "the lead's first name" },
  { token: "{rep_name}", meaning: "the sender's name" },
  { token: "{rep_title}", meaning: "the sender's job title" },
  {
    token: "{rep_title_line}",
    meaning: 'job title and company, for example "Title - Alphaleo"',
  },
  { token: "{company_line}", meaning: "the company name" },
  { token: "{rep_phone}", meaning: "the sender's phone number" },
  { token: "{company_website}", meaning: "the company website" },
  { token: "{company_linkedin}", meaning: "the company LinkedIn page" },
  { token: "{company_location}", meaning: "the company location" },
  { token: "{company_tagline}", meaning: "the company tagline" },
];
