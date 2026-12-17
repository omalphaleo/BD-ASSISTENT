/**
 * Picks the hint the campaign wizard shows when the rep has no mailbox they may send from (M7-B7).
 *
 * Needed so a rep whose mailbox is pending, rejected or revoked sees why the sender list is
 * empty and where to fix it, instead of a confusing blank. The wizard calls mailboxHint() with the
 * mailboxes the server did not offer; the server stays the real gate (B1), this only words it.
 */
import type { OwnMailboxResponse } from "@/lib/api/types.gen";

/** Where the rep connects or checks a mailbox (the own Mailboxes screen, M7-B5). */
export const MAILBOXES_PATH = "/mailboxes";

/** Text and link of the hint; the wizard renders it as a notice with a link. */
export type MailboxHint = Readonly<{ message: string; linkText: string; href: string }>;

const LINK_TEXT = "Go to My mailboxes";

const PENDING_MESSAGE = "Your mailbox is waiting for admin approval.";
const REJECTED_MESSAGE = "An admin rejected your mailbox, so it cannot send.";
const REVOKED_MESSAGE = "An admin revoked your mailbox's approval, so it cannot send.";
/** Also the fallback when the status list is empty, failed to load or holds nothing actionable. */
const GENERIC_MESSAGE =
  "You have no mailbox approved for sending. Connect one under My mailboxes.";

/**
 * Chooses one hint for the mailboxes the server did not offer.
 *
 * With several, the most actionable state wins: pending (nothing to do but wait), then rejected,
 * then revoked. Any other case (no mailbox, only unconnected ones, a failed lookup) gets the
 * generic "connect a mailbox" hint.
 */
export function mailboxHint(
  unselectable: readonly Pick<OwnMailboxResponse, "connection_status">[],
): MailboxHint {
  const has = (status: OwnMailboxResponse["connection_status"]) =>
    unselectable.some((mailbox) => mailbox.connection_status === status);
  let message = GENERIC_MESSAGE;
  if (has("pending_approval")) message = PENDING_MESSAGE;
  else if (has("rejected")) message = REJECTED_MESSAGE;
  else if (has("revoked")) message = REVOKED_MESSAGE;
  return { message, linkText: LINK_TEXT, href: MAILBOXES_PATH };
}
