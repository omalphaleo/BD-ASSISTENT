/**
 * Frame of every signed-in screen: a left sidebar, a slim top strip and the content area.
 *
 * Needed so all screens share one look and the user always sees who is signed in and can sign
 * out. The sidebar (`NavBar`) holds the navigation; the strip at the top right holds the alerts
 * bell and account menu. Below 1024px the sidebar is replaced by the menu drawer
 * (`MobileNav`); on wide screens a button in the strip hides or shows the sidebar (`ShellFrame`).
 * It only displays what the server returned from `/auth/me`; it decides no access.
 */
import type { ReactNode } from "react";

import type { UserResponse } from "@/lib/api-client";

import ClockBanner from "./admin/sending/ClockBanner";
import AppBackdrop from "./AppBackdrop";
import MobileNav from "./MobileNav";
import NavBar from "./NavBar";
import NotificationBell from "./notifications/NotificationBell";
import ShellFrame, { SidebarLogoButton, SidebarResizer, SidebarToggle } from "./ShellFrame";
import "./shell-theme.css"; // T-583: light sidebar and white top bar (global selectors)
import UserMenu from "./UserMenu";
import { ToastProvider } from "./ui/Toast";

/** Renders the shell around `children` for the given signed-in user. */
export default function AppShell({
  user,
  children,
}: Readonly<{ user: UserResponse; children: ReactNode }>) {
  return (
    <ShellFrame>
      {/* T-591: login-style background shapes, drawn behind everything (z-index -1). */}
      <AppBackdrop />
      <aside id="app-sidebar" className="app-sidebar">
        {/* T-583: the logo image lives in public/brand/alphaleo-logo.png (served at /brand/...). */}
        <div className="app-brand app-brand-logo">
          {/* eslint-disable-next-line @next/next/no-img-element -- fixed local logo, no optimisation needed */}
          <img src="/brand/alphaleo-logo.png" alt="Alphaleo BD" />
          {/* T-593: the bare lion mark of the half-width rail; it reopens the full sidebar. */}
          <SidebarLogoButton />
        </div>
        <NavBar />
        <div className="sidebar-account">
          <UserMenu user={user} variant="sidebar" />
        </div>
        {/* Drag handle on the right edge: changes the sidebar width (remembered). */}
        <SidebarResizer />
      </aside>
      <div className="app-content">
        <header className="app-topbar">
          {/* Wide screens: hides or shows the sidebar (the choice is remembered). */}
          <SidebarToggle />
          {/* Narrow screens have no sidebar: the brand and the drawer button take its place. */}
          <strong className="app-brand app-brand-compact">Alphaleo BD</strong>
          <div className="app-user">
            {/* M5-A10: the alerts bell; it only shows what the server returns for this user. */}
            <NotificationBell />
            {/* T-596: the account menu is back in the top bar too (My profile and Sign out). */}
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
    </ShellFrame>
  );
}
