/**
 * The hand-off from the Leads page to the campaign wizard (task M4-B2 follow-up).
 *
 * Needed so "Add to campaign" on the Leads page can pass what the rep selected (the applied
 * search filters, plus the ticked lead ids when individual rows were ticked) to the wizard on
 * another page without putting leads in the URL. It lives in sessionStorage for the current tab
 * only; every read and write is wrapped because storage can be blocked or empty. Holds no rule:
 * the server re-applies the filters and the eligibility rules when the campaign is created.
 */
import type { FilterSet } from "@/lib/search/filters";

/** The one sessionStorage key used for the hand-off. */
export const HANDOFF_KEY = "alphaleo.campaign-handoff";

/** What the Leads page selected. `personIds` is null for "select all matching". */
export type CampaignHandoff = Readonly<{
  filters: FilterSet;
  personIds: string[] | null;
  count: number;
}>;

/** Stores the selection for the wizard; returns false when storage is unavailable. */
export function saveHandoff(handoff: CampaignHandoff): boolean {
  try {
    window.sessionStorage.setItem(HANDOFF_KEY, JSON.stringify(handoff));
    return true;
  } catch {
    return false;
  }
}

/** Reads the stored selection, or null when there is none or it is not valid. */
export function readHandoff(): CampaignHandoff | null {
  try {
    const raw = window.sessionStorage.getItem(HANDOFF_KEY);
    if (raw === null) return null;
    const value: unknown = JSON.parse(raw);
    if (typeof value !== "object" || value === null) return null;
    const { filters, personIds, count } = value as Record<string, unknown>;
    const idsOk =
      personIds === null ||
      (Array.isArray(personIds) && personIds.every((id) => typeof id === "string"));
    if (typeof filters !== "object" || filters === null || !idsOk || typeof count !== "number") {
      return null;
    }
    return { filters: filters as FilterSet, personIds: personIds as string[] | null, count };
  } catch {
    return null;
  }
}

/** Forgets the stored selection (after the draft exists, or when the rep picks a segment). */
export function clearHandoff(): void {
  try {
    window.sessionStorage.removeItem(HANDOFF_KEY);
  } catch {
    // Nothing to clear when storage is blocked.
  }
}
