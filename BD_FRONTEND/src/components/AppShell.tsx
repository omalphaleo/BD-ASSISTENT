/**
 * Frame of every signed-in screen: header, navigation and content area (task B3, Phase 4 menus).
 *
 * Needed so all screens share one look and the user always sees who is signed in and can sign
 * out. It only displays what the server returned from `/auth/me`; it decides no access.
 */
import type { ReactNode } from "react";

import type { UserResponse } from "@/lib/api-client";

import ClockBanner from "./admin/sending/ClockBanner";
import MobileNav from "./MobileNav";
import NavBar from "./NavBar";
import NotificationBell from "./notifications/NotificationBell";
import ThemeToggle from "./ThemeToggle";
import UserMenu from "./UserMenu";
import { ToastProvider } from "./ui/Toast";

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
          {/* M5-A10: the alerts bell; it only shows what the server returns for this user. */}
          <NotificationBell />
          <ThemeToggle />
          {/* Wide screens: account menu with My profile and Sign out. Narrow: the drawer button. */}
          <div className="app-user-menu">
            <UserMenu user={user} />
          </div>
          <MobileNav user={user} />
        </div>
      </header>
      {/* M5-A9: reminder that the test clock is shifted; renders nothing for non-admins. */}
      <ClockBanner role={user.role} />
      {/* One toast region for the whole signed-in app (T-204); components call useToast(). */}
      <ToastProvider>
        <main className="app-main">{children}</main>
      </ToastProvider>
    </div>
  );
}
