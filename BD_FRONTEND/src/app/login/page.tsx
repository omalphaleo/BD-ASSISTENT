/**
 * Login page (task B3).
 *
 * Needed as the public entry to the app. A visitor who is already signed in is sent straight to
 * the app, so the form is only shown to signed-out visitors. The form itself is a client component;
 * LoginShell (T-538) only draws the page around it.
 */
import { redirect } from "next/navigation";

import LoginForm from "@/components/LoginForm";
import LoginShell from "@/components/login/LoginShell";
import { getSessionState } from "@/lib/auth-server";

/** Redirects signed-in visitors into the app (or change-password); otherwise renders the form. */
export default async function LoginPage() {
  const session = await getSessionState();
  if (session.status === "signed-in") {
    // A pending first-login reset goes to the change-password page (A7), not the app.
    redirect(session.user.must_change_password ? "/change-password" : "/leads");
  }

  return (
    <LoginShell>
      <LoginForm />
    </LoginShell>
  );
}
