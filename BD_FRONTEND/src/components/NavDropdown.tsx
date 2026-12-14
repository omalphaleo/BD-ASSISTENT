"use client";

/**
 * A header drop-down: a button (or a link plus a small arrow button) that opens a short list of links.
 *
 * Needed for the Leads group, the Admin menu and the user menu (Phase 4). It follows the
 * disclosure pattern: the button has `aria-expanded`, Escape closes it and returns focus to the
 * button, a click or Tab outside closes it, and choosing a link closes it. Links keep normal
 * link behaviour (so keyboard, middle-click and screen readers work); it decides no access.
 */
import Link from "next/link";
import { useId, useRef, useState, type FocusEvent, type KeyboardEvent, type ReactNode } from "react";

import type { NavLinkItem } from "@/lib/nav-menu";

export type NavDropdownProps = Readonly<{
  label: string;
  /** Text or markup inside the button when it differs from `label`. */
  buttonContent?: ReactNode;
  items: readonly NavLinkItem[];
  /** The path of the page being shown, to mark the current item. */
  activePath: string | null;
  /** True when the page shown belongs to this menu (underlines the trigger). */
  active: boolean;
  /** When set, the label is a link to this path and a separate arrow button opens the menu. */
  href?: string;
  /** Extra content at the end of the list, such as the Sign out button. */
  footer?: ReactNode;
  align?: "start" | "end";
}>;

/** The small downward arrow shared by every trigger. */
function Chevron() {
  return (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
      <path d="m6 9 6 6 6-6" />
    </svg>
  );
}

/** Renders the trigger and, while open, the list of links. */
export default function NavDropdown({
  label,
  buttonContent,
  items,
  activePath,
  active,
  href,
  footer,
  align = "start",
}: NavDropdownProps) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const listId = useId();

  function onKeyDown(event: KeyboardEvent) {
    if (event.key === "Escape" && open) {
      event.stopPropagation();
      setOpen(false);
      buttonRef.current?.focus();
    }
  }

  // Close when focus leaves the whole control (Tab away or a click elsewhere).
  function onBlur(event: FocusEvent) {
    if (!rootRef.current?.contains(event.relatedTarget as Node | null)) setOpen(false);
  }

  const button = (
    <button
      ref={buttonRef}
      type="button"
      className="nav-dropdown-button"
      aria-expanded={open}
      aria-controls={open ? listId : undefined}
      aria-label={href ? `${label} menu` : undefined}
      onClick={() => setOpen((value) => !value)}
    >
      {href ? null : <span>{buttonContent ?? label}</span>}
      <Chevron />
    </button>
  );

  return (
    <div
      ref={rootRef}
      className="nav-dropdown"
      data-active={active ? "true" : undefined}
      onKeyDown={onKeyDown}
      onBlur={onBlur}
    >
      {href ? (
        <>
          <Link
            href={href}
            className="nav-dropdown-link"
            aria-current={activePath === href ? "page" : undefined}
          >
            {label}
          </Link>
          {button}
        </>
      ) : (
        button
      )}
      {open && (
        <ul id={listId} className={`nav-dropdown-list nav-dropdown-${align}`}>
          {items.map((item) => (
            <li key={item.path}>
              <Link
                href={item.path}
                aria-current={item.path === activePath ? "page" : undefined}
                onClick={() => setOpen(false)}
              >
                {item.label}
              </Link>
            </li>
          ))}
          {footer && <li>{footer}</li>}
        </ul>
      )}
    </div>
  );
}
