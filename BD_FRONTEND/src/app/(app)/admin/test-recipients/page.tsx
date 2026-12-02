/**
 * The Test recipients admin screen (shell from task M5-A0, filled in task M5-A9).
 *
 * Needed so an admin can maintain the only addresses that may receive email until real sending
 * is on (D-081). Holds no logic; the panel and the server do the work.
 */
import TestRecipientsPanel from "@/components/admin/sending/TestRecipientsPanel";

/** Renders the test-recipient allow-list editor. */
export default function TestRecipientsPage() {
  return (
    <section>
      <h1>Test recipients</h1>
      <TestRecipientsPanel />
    </section>
  );
}
