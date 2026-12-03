/**
 * Form helpers for the email structure editor (task M4-A5, D-084, D-112).
 *
 * Needed so turning a structure into form values, and the form values back into the smallest
 * valid update request, is one tested function pair instead of logic inside the component.
 * Admins edit values only: a fixed section's text, an AI section's instruction, character limit
 * and whether it is optional, and the word limits. Whether placeholders are known, whether the footer keeps
 * its unsubscribe line and whether a fixed section may carry a limit are decided by the server
 * and shown as its message. Names, kinds and order are never sent.
 */
import type { SectionUpdate, StructureResponse, StructureUpdate } from "@/lib/content/api";
import { parseLimit } from "@/lib/content/config";

/** Form values of one section (the text boxes hold strings). */
export type SectionDraft = { content: string; maxChars: string; optional: boolean };

/** Form values of a whole structure. */
export type StructureDraft = {
  minWords: string;
  maxWords: string;
  sections: Record<string, SectionDraft>;
};

/** The outcome of reading the form: a request body (null when nothing changed) or a message. */
export type UpdatePlan =
  | { ok: true; body: StructureUpdate | null }
  | { ok: false; message: string };

const LIMIT_MESSAGE = "Word and character limits must be whole numbers above zero.";

/** Fills the form from a loaded structure. */
export function toStructureDraft(structure: StructureResponse): StructureDraft {
  const sections: Record<string, SectionDraft> = {};
  for (const section of structure.sections) {
    sections[section.name] = {
      content: section.content,
      maxChars: section.max_chars === null ? "" : String(section.max_chars),
      optional: section.is_optional,
    };
  }
  return {
    minWords: structure.min_words === null ? "" : String(structure.min_words),
    maxWords: String(structure.max_words),
    sections,
  };
}

/** Builds the change for one section, or null when the admin changed nothing in it. */
function sectionChange(
  saved: StructureResponse["sections"][number],
  draft: SectionDraft,
): SectionUpdate | null | "invalid" {
  const change: SectionUpdate = { name: saved.name };
  if (saved.kind === "fixed") {
    // A fixed section can only have its text changed (the server rejects anything else).
    if (draft.content === saved.content) return null;
    change.content = draft.content;
    return change;
  }
  // An AI section's content is its instruction to the AI; the server refuses a blank one.
  if (draft.content !== saved.content) change.content = draft.content;
  const limit = parseLimit(draft.maxChars);
  if (limit.kind === "invalid") return "invalid";
  if (limit.kind === "value" && limit.value !== saved.max_chars) change.max_chars = limit.value;
  if (draft.optional !== saved.is_optional) change.is_optional = draft.optional;
  return Object.keys(change).length > 1 ? change : null;
}

/**
 * Compares the form with the saved structure and builds the smallest update request.
 *
 * A blank limit box means "leave as it is" (the server cannot clear a limit), so it is never
 * sent. Returns `{ ok: true, body: null }` when nothing changed.
 */
export function buildStructureUpdate(
  saved: StructureResponse,
  draft: StructureDraft,
): UpdatePlan {
  const body: StructureUpdate = {};

  const max = parseLimit(draft.maxWords);
  const min = parseLimit(draft.minWords);
  if (max.kind === "invalid" || min.kind === "invalid") return { ok: false, message: LIMIT_MESSAGE };
  if (max.kind === "value" && max.value !== saved.max_words) body.max_words = max.value;
  if (min.kind === "value" && min.value !== saved.min_words) body.min_words = min.value;

  const sections: SectionUpdate[] = [];
  for (const section of saved.sections) {
    const change = sectionChange(section, draft.sections[section.name]);
    if (change === "invalid") return { ok: false, message: LIMIT_MESSAGE };
    if (change) sections.push(change);
  }
  if (sections.length > 0) body.sections = sections;

  return { ok: true, body: Object.keys(body).length > 0 ? body : null };
}
