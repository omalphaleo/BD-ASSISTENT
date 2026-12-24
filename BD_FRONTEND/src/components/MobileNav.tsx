"use client";

/**
 * The menu button and drawer for narrow screens.
 *
 * Needed because the header cannot hold every link below about 900px (Phase 4). The button opens
 * the shared drawer (focus trapped, Escape closes, focus returns to the button) with the same
 * entries as the wide header, the account details and Sign out. Choosing a link closes it. Shown
 * only on narrow screens by CSS; it decides no access.
 */
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";

import Dialog from "@/components/ui/Dialog";
import type { UserResponse } from "@/lib/api-client";
import { activeNavPath, isGroupActive } from "@/lib/nav-active";
import { buildNavModel, type NavLinkItem } from "@/lib/nav-menu";

import LogoutButton from "./LogoutButton";

/** Renders the hamburger button and, while open, the drawer. */
export default function MobileNav({ user }: Readonly<{ user: UserResponse }>) {
  const [open, setOpen] = useState(false);
  const pathname = usePathname() ?? "";
  const model = buildNavModel(user.role);
  const activePath = activeNavPath(model.allItems, pathname);
  const close = () => setOpen(false);

  function link(item: NavLinkItem, { nested = false, highlight = false } = {}) {
    return (
      <li key={item.path} className={nested ? "drawer-nested" : undefined}>
        <Link
          href={item.path}
          aria-current={item.path === activePath ? "page" : undefined}
          data-active={highlight ? "true" : undefined}
          onClick={close}
        >
          {item.label}
        </Link>
      </li>
    );
  }

  return (
    <>
      <button
        type="button"
        className="icon-button app-menu-button"
        aria-label="Open menu"
        aria-expanded={open}
        onClick={() => setOpen(true)}
      >
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
          <path d="M4 6h16M4 12h16M4 18h16" />
        </svg>
      </button>
      {open && (
        <Dialog title="Menu" placement="right" onClose={close}>
          <nav aria-label="Menu" className="drawer-nav">
            <ul>
              {model.primary.map((entry) =>
                entry.kind === "link" ? (
                  link(entry)
                ) : (
                  <li key={entry.path}>
                    <ul>
                      {link(
                        { label: entry.label, path: entry.path },
                        { highlight: isGroupActive(activePath, entry.children, entry.path) },
                      )}
                      {entry.children.map((child) => link(child, { nested: true }))}
                    </ul>
                  </li>
                ),
              )}
            </ul>
            {model.adminMenu.length > 0 && (
              <>
                <p className="drawer-heading">Admin</p>
                <ul>{model.adminMenu.map((item) => link(item))}</ul>
              </>
            )}
            <p className="drawer-heading">
              {user.email} ({user.role})
            </p>
            <ul>
              {model.userMenu.map((item) => link(item))}
              <li>
                <LogoutButton inMenu />
              </li>
            </ul>
          </nav>
        </Dialog>
      )}
    </>
  );
}
