/**
 * Display helpers for contact history and the same-account note (task M3-B4, D-026, D-027).
 *
 * Needed so the wording of a contact line and of the colleague note lives in one tested place
 * instead of inside the components. Presentation only: the server decides what history exists
 * and which colleagues count as "already engaging" the company.
 */

/** The fields of a contact entry used to describe it. */
export type ContactLike = Readonly<{
  direction: string;
  status: string;
  rep_email: string | null;
}>;

const STATUS_LABELS: Record<string, string> = {
  sent: "sent",
  opened: "opened",
  bounced: "bounced",
  replied: "replied",
  demoed: "demo booked",
};

/** Describes one contact, for example "Email sent by rep@x.example" or "Reply received". */
export function describeContact(entry: ContactLike): string {
  const status = STATUS_LABELS[entry.status] ?? entry.status;
  if (entry.direction === "inbound") return `Email ${status} from the lead`;
  const who = entry.rep_email ?? "a former user";
  return `Email ${status} by ${who}`;
}

/** Builds the same-account sentence from the colleagues' addresses, or null when there are none. */
export function sameAccountMessage(emails: readonly string[]): string | null {
  if (emails.length === 0) return null;
  const names = emails.length <= 2 ? emails.join(" and ") : `${emails.slice(0, 2).join(", ")} and ${emails.length - 2} more`;
  return `${names} ${emails.length === 1 ? "is" : "are"} already engaging this company.`;
}
