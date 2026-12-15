/**
 * Layout of every signed-in screen: session check plus the app shell (task B3).
 *
 * Needed so no signed-in screen renders for a signed-out visitor. It asks the backend
 * (`/auth/me`, server-side, with the visitor's own cookie) who is signed in: a 401 redirects to
 * /login before anything renders. A layout does not re-run on client-side navigation, so the
 * check runs on a full page load and on `router.refresh()`; a session that expires in between is
 * caught by the 401 handling in `lib/api-client.ts`. The server still enforces access on every API call.
 * The same `/auth/me` answer carries the session's CSRF token (task B12), which goes to the
 * browser only through `AuthProvider`.
 */
import { redirect } from "next/navigation";
import type { ReactNode } from "react";

import AppShell from "@/components/AppShell";
import { AuthProvider } from "@/lib/auth-context";
import { getSessionState } from "@/lib/auth-server";

/** Wraps the signed-in routes; redirects to /login when nobody is signed in. */
export default async function AppLayout({ children }: Readonly<{ children: ReactNode }>) {
  const session = await getSessionState();

  if (session.status === "signed-out") {
    redirect("/login");
  }
  if (session.status === "unavailable") {
    // Not a redirect: sending the user to /login while the backend is down could loop.
    return (
      <main className="app-main">
        <h1>Backend unavailable</h1>
        <p>The server did not answer. Please try again in a moment.</p>
      </main>
    );
  }

  if (session.user.must_change_password) {
    // First login with a temporary password: only the change-password page may be used (A7).
    redirect("/change-password");
  }

  // The token is split off so only AuthProvider ever sees it; the shell gets the plain user.
  const { csrf_token: csrfToken, ...user } = session.user;

  return (
    <AuthProvider user={user} csrfToken={csrfToken}>
      <AppShell user={user}>{children}</AppShell>
    </AuthProvider>
  );
}
