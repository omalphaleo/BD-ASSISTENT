"use client";

/**
 * The Sending limits screen (shell from task M5-A0, filled in task M5-A9, read-only for reps in T-547).
 *
 * Needed so an admin can set the global sending limits, the window and the default time zone
 * (D-083) while a rep can see them without being able to save. The read-only choice only hides
 * the save controls; the server refuses a rep's PUT whatever the screen shows.
 */
import DefaultTimezoneField from "@/components/admin/sending/DefaultTimezoneField";
import LimitsForm from "@/components/admin/sending/LimitsForm";
import PageHeader from "@/components/ui/PageHeader";
import { useCurrentUser } from "@/lib/auth-context";

/** Renders the sending limits and the default time zone, editable for an admin only. */
export default function SendingLimitsPage() {
  const readOnly = useCurrentUser().role !== "admin";
  return (
    <section>
      <PageHeader
        title="Email Sending Settings"
        // description="Configure mailbox limits, contact frequency, and email delivery schedules."
      />
      <LimitsForm readOnly={readOnly} />
      <h2>Default time zone</h2>
      <DefaultTimezoneField readOnly={readOnly} />
    </section>
  );
}
