/**
 * The Sending limits admin screen (shell from task M5-A0, filled in task M5-A9).
 *
 * Needed so an admin can set the global sending limits, the window and the default time zone
 * (D-083). Holds no logic; the form and the server do the work.
 */
import DefaultTimezoneField from "@/components/admin/sending/DefaultTimezoneField";
import LimitsForm from "@/components/admin/sending/LimitsForm";
import PageHeader from "@/components/ui/PageHeader";

/** Renders the sending limits and the default time zone. */
export default function SendingLimitsPage() {
  return (
    <section>
      <PageHeader
        title="Email Sending Settings"
        description="Configure mailbox limits, contact frequency, and email delivery schedules."
      />
      <LimitsForm />
      <h2>Default time zone</h2>
      <DefaultTimezoneField />
    </section>
  );
}
