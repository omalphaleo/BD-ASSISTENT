/**
 * The Mailboxes admin screen (shell from task M5-A0, filled in task M5-A9).
 *
 * Needed so an admin can add, rename, assign and switch on or off the sending mailboxes (D-002).
 * Holds no logic; the panel and the server do the work.
 */
import MailboxesPanel from "@/components/admin/sending/MailboxesPanel";

/** Renders the mailbox administration. */
export default function MailboxesPage() {
  return (
    <section>
      <h1>Mailboxes</h1>
      <MailboxesPanel />
    </section>
  );
}
