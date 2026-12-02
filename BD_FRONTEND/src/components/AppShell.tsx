/**
 * Frame of every signed-in screen: header, navigation and content area (task B3).
 *
 * Needed so all screens share one look and the user always sees who is signed in and can sign
 * out. It only displays what the server returned from `/auth/me`; it decides no access.
 */
import type { ReactNode } from "react";

import type { UserResponse } from "@/lib/api-client";

import ClockBanner from "./admin/sending/ClockBanner";
import LogoutButton from "./LogoutButton";
import NavBar from "./NavBar";
import NotificationBell from "./notifications/NotificationBell";
import ThemeToggle from "./ThemeToggle";

/** Renders the shell around `children` for the given signed-in user. */
export default function AppShell({
  user,
  children,
}: Readonly<{ user: UserResponse; children: ReactNode }>) {
  return (
    <div className="app-shell">
      <header className="app-header">
        <strong className="app-brand">Alphaleo BD</strong>
        <NavBar />
        <div className="app-user">
          <span>
            {user.email} ({user.role})
          </span>
          {/* M5-A10: the alerts bell; it only shows what the server returns for this user. */}
          <NotificationBell />
          <ThemeToggle />
          <LogoutButton />
        </div>
      </header>
      {/* M5-A9: reminder that the test clock is shifted; renders nothing for non-admins. */}
      <ClockBanner role={user.role} />
      <main className="app-main">{children}</main>
    </div>
  );
}
