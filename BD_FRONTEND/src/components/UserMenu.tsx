"use client";

/**
 * The user menu in the header: who is signed in, My profile and Sign out.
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

/** Renders the account button and its menu. */
export default function UserMenu({ user }: Readonly<{ user: UserResponse }>) {
  const pathname = usePathname() ?? "";
  const model = buildNavModel(user.role);
  const activePath = activeNavPath(model.allItems, pathname);

  return (
    <NavDropdown
      label="Account"
      buttonContent={`${user.email} (${user.role})`}
      items={model.userMenu}
      activePath={activePath}
      active={model.userMenu.some((item) => item.path === activePath)}
      footer={<LogoutButton inMenu />}
      align="end"
    />
  );
}
