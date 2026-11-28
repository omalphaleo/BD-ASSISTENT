/**
 * Display helpers for the Unassigned leads screen (task M3-B3).
 *
 * Needed so the wording of a lead's name and of the result message lives in one tested place
 * instead of inside the component. Presentation only: the server decides who may assign, checks
 * the owner and changes the leads all or nothing, so nothing here checks a role or a rule.
 */

/** The fields of a lead row used to build its display name. */
export type NamedLead = Readonly<{ first_name: string; last_name: string | null }>;

/** Returns "First Last", or just the first name when there is no last name. */
export function leadName(lead: NamedLead): string {
  return [lead.first_name, lead.last_name].filter(Boolean).join(" ");
}

/** Builds the message shown after an assignment, from the server's counts. */
export function assignedNotice(assigned: number, unchanged: number): string {
  const leads = (count: number) => `${count} lead${count === 1 ? "" : "s"}`;
  if (assigned === 0) return `No change: ${leads(unchanged)} already had this owner.`;
  const base = `Assigned ${leads(assigned)}.`;
  return unchanged > 0 ? `${base} ${leads(unchanged)} already had this owner.` : base;
}
