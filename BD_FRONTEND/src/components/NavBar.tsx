"use client";

/**
 * The vertical side navigation of the signed-in shell (replaces the top navbar).
 *
 * Needed so every page shares one left-hand menu: the primary pages (Dashboard, Leads with Import
 * and Opt-outs, Campaigns, Review, Outbox, Inbox (the Replies page), Knowledge base) and, at the end, the admin pages
 * (Writing style, Configuration, Dev testing). It keeps the entries, order, role visibility and active-page
 * logic of `buildNavModel` / `activeNavPath`: only the look changed. A group (Leads, Admin menu)
 * is an expandable section: its toggle has `aria-expanded`, and it opens by itself while one of
 * its pages is the current one. Hiding a link is cosmetic, the server enforces access. Below
 * 1024px CSS hides the sidebar and the drawer (`MobileNav`) takes over.
 */
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useId, useState } from "react";

import { useCurrentUser } from "@/lib/auth-context";
import { activeNavPath, isGroupActive } from "@/lib/nav-active";
import { buildNavModel, type NavLinkItem } from "@/lib/nav-menu";

import NavIcon, { ADMIN_MENU_ICON_KEY } from "./NavIcons";

type GroupProps = Readonly<{
  label: string;
  /** Page path of the group's own link; absent for a group that is only a toggle (Admin menu). */
  href?: string;
  iconKey: string;
  items: readonly NavLinkItem[];
  activePath: string | null;
}>;

/** The small chevron that shows whether a section is open. */
function Chevron({ open }: Readonly<{ open: boolean }>) {
  return (
    <svg
      className={open ? "side-chevron side-chevron-open" : "side-chevron"}
      viewBox="0 0 24 24"
      width="12"
      height="12"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.4"
      aria-hidden="true"
    >
      <path d="m6 9 6 6 6-6" />
    </svg>
  );
}

/** An expandable section: opens by itself while one of its pages is current. */
function SideGroup({ label, href, iconKey, items, activePath }: GroupProps) {
  const listId = useId();
  const groupActive = isGroupActive(activePath, items, href);
  // Put on the parent row (link or button): the one hook the highlight style uses. It follows the
  // current page only, never whether the section is open.
  const highlight = groupActive ? "true" : undefined;
  // A manual open or close only holds for the page it was made on; moving to another page goes
  // back to "open while one of my pages is current".
  const [manual, setManual] = useState<{ open: boolean; forPath: string | null } | null>(null);
  const open = manual !== null && manual.forPath === activePath ? manual.open : groupActive;
  const toggle = () => setManual({ open: !open, forPath: activePath });

  return (
    <div className="side-group" data-active={groupActive ? "true" : undefined}>
      {href ? (
        <div className="side-group-head">
          <Link
            href={href}
            className="side-link"
            aria-label={label} // T-649: the collapsed rail hides the label, so the name is set here
            title={label}
            aria-current={activePath === href ? "page" : undefined}
            data-active={highlight}
          >
            <NavIcon iconKey={iconKey} />
            <span className="side-label">{label}</span>
          </Link>
          <button
            type="button"
            className="side-toggle"
            aria-label={`${label} menu`}
            aria-expanded={open}
            aria-controls={open ? listId : undefined}
            onClick={toggle}
          >
            <Chevron open={open} />
          </button>
        </div>
      ) : (
        <button
          type="button"
          className="side-link side-link-button"
          aria-label={label}
          title={label}
          aria-expanded={open}
          aria-controls={open ? listId : undefined}
          onClick={toggle}
          data-active={highlight}
        >
          <NavIcon iconKey={iconKey} />
          <span className="side-label">{label}</span>
          <Chevron open={open} />
        </button>
      )}
      {open && (
        <ul id={listId} className="side-sublist">
          {items.map((item) => (
            <li key={item.path}>
              <Link
                href={item.path}
                className="side-sublink"
                aria-current={item.path === activePath ? "page" : undefined}
              >
                <NavIcon iconKey={item.path} />
                <span className="side-label">{item.label}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Renders the links the current role would normally see and marks the active one. */
export default function NavBar() {
  const { role } = useCurrentUser();
  const pathname = usePathname() ?? "";

  const model = buildNavModel(role);
  const activePath = activeNavPath(model.allItems, pathname);

  return (
    <nav className="side-nav" aria-label="Main">
      {model.primary.map((entry) =>
        entry.kind === "group" ? (
          <SideGroup
            key={entry.path}
            label={entry.label}
            iconKey={entry.path}
            href={entry.path}
            items={entry.children}
            activePath={activePath}
          />
        ) : (
          <Link
            key={entry.path}
            href={entry.path}
            className="side-link"
            aria-label={entry.label}
            title={entry.label}
            aria-current={entry.path === activePath ? "page" : undefined}
          >
            <NavIcon iconKey={entry.path} />
            <span className="side-label">{entry.label}</span>
          </Link>
        ),
      )}
      {model.adminMenu.length > 1 && (
        <SideGroup
          label="Settings"
          iconKey={ADMIN_MENU_ICON_KEY}
          items={model.adminMenu}
          activePath={activePath}
        />
      )}
      {/* One entry only (Settings, for a rep): a plain link, not a menu of one. */}
      {model.adminMenu.length === 1 && (
        <Link
          href={model.adminMenu[0].path}
          className="side-link"
          aria-label={model.adminMenu[0].label}
          title={model.adminMenu[0].label}
          aria-current={model.adminMenu[0].path === activePath ? "page" : undefined}
        >
          <NavIcon iconKey={model.adminMenu[0].path} />
          <span className="side-label">{model.adminMenu[0].label}</span>
        </Link>
      )}
    </nav>
  );
}
