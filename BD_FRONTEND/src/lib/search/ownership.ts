/**
 * Pure ownership conflict helpers for the Leads search screen.
 *
 * Used by both admin lead reassignment ("Assign to") and campaign creation ("Add to campaign")
 * so conflict detection, summary labels and exclusion splits follow one shared rule.
 */
import type { OwnerSummary, SearchRow } from "@/lib/api/types.gen";
import { displayName } from "@/lib/search/format";

export type UserIdentity = Readonly<{
  id?: string | null;
  email?: string | null;
}>;

export type LeadOwnershipInfo = Readonly<{
  person_id: string;
  name: string;
  owner: OwnerSummary | null;
}>;

export type ConflictingLead = Readonly<{
  person_id: string;
  name: string;
  ownerName: string;
}>;

/** Extracts the minimal ownership snapshot needed for conflict warnings from a search row. */
export function toLeadOwnershipInfo(row: SearchRow): LeadOwnershipInfo {
  return {
    person_id: row.person_id,
    name: displayName(row),
    owner: row.owner,
  };
}

/**
 * Returns true when `owner` names a real user other than `user`.
 * Unassigned leads (`null` or `"Unassigned"`) never count as a conflict.
 */
export function isOwnedByAnotherRep(
  owner: OwnerSummary | null | undefined,
  user: UserIdentity,
): boolean {
  if (!owner || owner.name === "Unassigned") return false;
  if (user.id && owner.id === user.id) return false;
  if (user.email && owner.name === user.email) return false;
  return Boolean(user.id || user.email);
}

/** Splits selected leads for admin assignment to `targetRep`. */
export function analyzeAssignConflicts(
  leads: readonly LeadOwnershipInfo[],
  targetRep: Readonly<{ id: string; email: string }>,
): Readonly<{
  conflicts: readonly ConflictingLead[];
  unassignedIds: readonly string[];
  allIds: readonly string[];
}> {
  const conflicts: ConflictingLead[] = [];
  const unassignedIds: string[] = [];
  const allIds: string[] = [];

  for (const lead of leads) {
    allIds.push(lead.person_id);
    if (!lead.owner || lead.owner.name === "Unassigned") {
      unassignedIds.push(lead.person_id);
    } else if (isOwnedByAnotherRep(lead.owner, targetRep)) {
      conflicts.push({
        person_id: lead.person_id,
        name: lead.name,
        ownerName: lead.owner.name,
      });
    }
  }

  return { conflicts, unassignedIds, allIds };
}

/** Splits selected leads for "Add to campaign" against the current user. */
export function analyzeCampaignConflicts(
  leads: readonly LeadOwnershipInfo[],
  currentUser: UserIdentity,
): Readonly<{
  conflicts: readonly ConflictingLead[];
  validIds: readonly string[];
}> {
  const conflicts: ConflictingLead[] = [];
  const validIds: string[] = [];

  for (const lead of leads) {
    if (lead.owner && isOwnedByAnotherRep(lead.owner, currentUser)) {
      conflicts.push({
        person_id: lead.person_id,
        name: lead.name,
        ownerName: lead.owner.name,
      });
    } else {
      validIds.push(lead.person_id);
    }
  }

  return { conflicts, validIds };
}
