/**
 * Display helpers for the lead page, its timeline and the erase result (tasks M3-B5, M3-B6).
 *
 * Needed so the names, places, timeline sentences and erase summary live in one tested place
 * instead of inside the components. Presentation only: the server decides what is stored, who may
 * erase and what an erase removed, so nothing here checks a role or a rule.
 */
import { flagLabel } from "@/lib/lead/flags";

/** The name fields shared by the lead and company-person answers. */
export type PersonName = Readonly<{ first_name: string; last_name: string | null }>;

/** Returns "First Last", or just the first name when there is no last name. */
export function fullName(person: PersonName): string {
  return [person.first_name, person.last_name].filter(Boolean).join(" ");
}

/** Joins city, state and country that are present, or returns null when none is. */
export function placeOf(place: Readonly<{ city: string | null; state: string | null; country: string | null }>): string | null {
  const parts = [place.city, place.state, place.country].filter(Boolean);
  return parts.length > 0 ? parts.join(", ") : null;
}

/** Reads one text field out of an event's detail, or undefined when it is not there. */
function detailText(detail: unknown, key: string): string | undefined {
  if (typeof detail !== "object" || detail === null) return undefined;
  const value = (detail as Record<string, unknown>)[key];
  return typeof value === "string" ? value : undefined;
}

/** Turns an unknown event code such as "import.updated" into "Import updated". */
function humanize(eventType: string): string {
  const text = eventType.replaceAll(/[._]/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Describes one timeline event in a sentence; unknown codes fall back to their own words. */
export function describeEvent(eventType: string, detail: unknown): string {
  switch (eventType) {
    case "flag.set":
      return `Flag set: ${flagLabel(detailText(detail, "flag_type") ?? "unknown")}`;
    case "flag.cleared":
      return `Flag cleared: ${flagLabel(detailText(detail, "flag_type") ?? "unknown")}`;
    case "note.added":
      return "Note added";
    case "owner.assigned":
      return "Owner assigned";
    case "person.merged":
      return "Merged with a duplicate record";
    default:
      return humanize(eventType);
  }
}

/** Sums the rows an erase removed, from the server's per-table counts. */
export function totalRemoved(counts: Readonly<Record<string, number>>): number {
  return Object.values(counts).reduce((sum, count) => sum + count, 0);
}

/** Builds the message shown after an erase, from the server's counts. */
export function describeErasure(counts: Readonly<Record<string, number>>, optOutsAdded: number): string {
  const total = totalRemoved(counts);
  const base = `Erased the lead and ${total - 1} related record${total - 1 === 1 ? "" : "s"}.`;
  return optOutsAdded > 0
    ? `${base} ${optOutsAdded} address${optOutsAdded === 1 ? " was" : "es were"} added to the opt-out list.`
    : `${base} The addresses were already on the opt-out list.`;
}
