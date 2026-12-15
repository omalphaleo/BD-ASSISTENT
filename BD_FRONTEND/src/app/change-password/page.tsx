/**
 * The forced change-password page (A7), outside the app shell.
 *
 * Needed because a user signed in with a temporary password may do nothing else until they choose
 * their own, so this page has no menu to wander off to. Signed-out visitors go to /login; a user
 * who has no pending change goes into the app. The form is a client component.
 */
import { redirect } from "next/navigation";

import ChangePasswordForm from "@/components/ChangePasswordForm";
import { getSessionState } from "@/lib/auth-server";

/** Shows the form to a signed-in user whose password change is pending; redirects everyone else. */
export default async function ChangePasswordPage() {
  const session = await getSessionState();
  if (session.status === "signed-out") {
    redirect("/login");
  }
  if (session.status === "signed-in" && !session.user.must_change_password) {
    redirect("/leads");
  }

  return (
    <main className="auth-page">
      <ChangePasswordForm />
    </main>
  );
}
