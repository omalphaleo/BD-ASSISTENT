"use client";

/**
 * Main navigation of the signed-in shell (task B3, reorganised in Phase 4).
 *
 * Shows the primary links (Dashboard, Leads with Import and Opt-outs, Campaigns, Review, Outbox,
 * Replies, Knowledge base) and, at the end, the admin menu (Settings, Admin, Dev testing). Each entry is
 * shown to the roles that saw it before; hiding a link is cosmetic, the server enforces access.
 * Below about 900px CSS hides this bar and the drawer (`MobileNav`) takes over.
 */
import Link from "next/link";
import { usePathname } from "next/navigation";

import { useCurrentUser } from "@/lib/auth-context";
import { activeNavPath } from "@/lib/nav-active";
import { buildNavModel } from "@/lib/nav-menu";

import NavDropdown from "./NavDropdown";

/** Renders the links the current role would normally see and marks the active one. */
export default function NavBar() {
  const { role } = useCurrentUser();
  const pathname = usePathname() ?? "";

  const model = buildNavModel(role);
  const activePath = activeNavPath(model.allItems, pathname);

  return (
    <nav className="app-nav" aria-label="Main">
      {model.primary.map((entry) =>
        entry.kind === "group" ? (
          <NavDropdown
            key={entry.path}
            label={entry.label}
            href={entry.path}
            items={entry.children}
            activePath={activePath}
            active={activePath === entry.path || entry.children.some((child) => child.path === activePath)}
          />
        ) : (
          <Link
            key={entry.path}
            href={entry.path}
            aria-current={entry.path === activePath ? "page" : undefined}
          >
            {entry.label}
          </Link>
        ),
      )}
      {model.adminMenu.length > 1 && (
        <NavDropdown
          label="Admin menu"
          items={model.adminMenu}
          activePath={activePath}
          active={model.adminMenu.some((item) => item.path === activePath)}
        />
      )}
      {/* One entry only (Settings, for a rep or manager): a plain link, not a menu of one. */}
      {model.adminMenu.length === 1 && (
        <Link
          href={model.adminMenu[0].path}
          aria-current={model.adminMenu[0].path === activePath ? "page" : undefined}
        >
          {model.adminMenu[0].label}
        </Link>
      )}
    </nav>
  );
}
