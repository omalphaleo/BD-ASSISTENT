/**
 * Wording for the "why can't I contact this person?" panel (task M3-B7).
 *
 * Needed so the reason and warning codes sent by the eligibility service read as plain sentences
 * in one tested place. No rule lives here: the server decides who may be contacted and sends the
 * codes; this file only words them, and falls back to the code itself for one this build does not
 * know, so a newer server never shows a blank line.
 */

const REASON_TEXT: Readonly<Record<string, string>> = {
  opted_out: "An address of this lead has opted out. Never contact them.",
  no_usable_email: "No usable work email address (none, bounced, personal or generic only).",
  replied: "The lead replied, so a person follows up instead of a new campaign.",
  qualified_or_handed_off: "Marked as qualified or handed off to sales.",
  possible_duplicate: "A possible duplicate of this lead is waiting for review.",
  cooling_off: "Contacted recently: still inside the cooling-off period.",
  contact_limit: "Too many emails were sent to this lead recently.",
};

const WARNING_TEXT: Readonly<Record<string, string>> = {
  unverified_email: "No verified email address, so delivery is not guaranteed.",
};

/** Turns a snake_case code into a sentence-style fallback, e.g. "new_rule" becomes "New rule". */
function humanize(code: string): string {
  const spaced = code.replaceAll("_", " ").trim();
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

/** The sentence for one blocking reason code. */
export function reasonText(code: string): string {
  return REASON_TEXT[code] ?? humanize(code);
}

/** The sentence for one non-blocking warning code. */
export function warningText(code: string): string {
  return WARNING_TEXT[code] ?? humanize(code);
}
