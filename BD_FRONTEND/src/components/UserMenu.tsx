"use client";

/**
 * The user menu in the top strip: who is signed in (avatar with initials, name), My profile and Sign out.
 *
 * Needed so the header stays short (Phase 4): the email and role sit on one button that opens a
 * small menu instead of a separate Sign out button. It shows what `/auth/me` returned and decides
 * nothing; signing out still goes through `LogoutButton`.
 */
import { usePathname } from "next/navigation";

import type { UserResponse } from "@/lib/api-client";
import { activeNavPath } from "@/lib/nav-active";
import { buildNavModel } from "@/lib/nav-menu";

import LogoutButton from "./LogoutButton";
import NavDropdown from "./NavDropdown";

/** Up to two capital letters from the part of the email before the "@" ("ada.lovelace" gives "AL"). */
export function initialsOf(email: string): string {
  const parts = email.split("@")[0].split(/[._\-\s]+/).filter(Boolean);
  const letters = parts.length > 1 ? parts[0][0] + parts[1][0] : (parts[0] ?? "?").slice(0, 2);
  return letters.toUpperCase();
}

/** The display name: the part of the email before the "@" (the API returns no separate name). */
function nameOf(email: string): string {
  return email.split("@")[0] || email;
}

/** Renders the account button (avatar, name, chevron) and its menu. */
export default function UserMenu({
  user,
  variant = "topbar",
}: Readonly<{ user: UserResponse; variant?: "topbar" | "sidebar" }>) {
  const pathname = usePathname() ?? "";
  const model = buildNavModel(user.role);
  const activePath = activeNavPath(model.allItems, pathname);

  return (
    <NavDropdown
      label="Account"
      buttonContent={
        <>
          <span className="user-avatar" aria-hidden="true">
            {initialsOf(user.email)}
          </span>
          {variant === "sidebar" ? (
            // T-596: name (the part of the email before "@") beside the avatar, the full email
            // below them; both are direct children so the sidebar CSS can lay them out in a grid.
            <>
              <span className="sidebar-account-name">{nameOf(user.email)}</span>
              <span className="sidebar-account-email">{user.email}</span>
            </>
          ) : (
            <>
              <span className="user-name">{user.email}</span>{" "}
              <span className="user-role">({user.role})</span>
            </>
          )}
        </>
      }
      items={model.userMenu}
      activePath={activePath}
      active={model.userMenu.some((item) => item.path === activePath)}
      footer={<LogoutButton inMenu />}
      align="end"
    />
  );
}
