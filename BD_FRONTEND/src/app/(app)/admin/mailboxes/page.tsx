/**
 * The Mailboxes tab (shell from task M5-A0, filled in task M5-A9, shared with reps in T-547).
 *
 * Needed so a rep can connect their own Outlook mailbox and see its approval status, and an admin
 * can also add, rename, assign, switch on or off every sending mailbox (D-002) and approve or
 * reject connections. Holds no logic; the tab component and the server do the work.
 */
import MailboxesTab from "@/components/admin/mailboxes/MailboxesTab";

/** Renders the Mailboxes tab. */
export default function MailboxesPage() {
  return <MailboxesTab />;
}
