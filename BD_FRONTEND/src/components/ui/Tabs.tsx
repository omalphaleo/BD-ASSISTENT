"use client";

/**
 * The shared tab bar used on every page (Leads status, Admin, Dev testing, Settings, Import,
 * Knowledge base items, monitor queue and email steps).
 *
 * Needed so every sub-navigation looks and behaves the same: buttons in one wrapping row, a solid
 * accent tab for the selected one, bold labels so widths never change, a 2px focus ring. It keeps
 * each bar's existing semantics, chosen by `variant` ("pressed", T-252: a `role="group"` of toggle
 * buttons with `aria-pressed`, for filter groups that are not page navigation):
 *  - "nav": a `<nav aria-label>` whose tabs are links (when `href` is set, route tabs) or buttons
 *    (state tabs); the current one has `aria-current="page"`.
 *  - "tablist": `role="tablist"` / `role="tab"` with `aria-selected` (and `aria-current`), a roving
 *    tab stop, and Left / Right / Home / End moving focus between tabs (Enter or Space still
 *    selects, as a click does, so arrow keys never trigger a search or a request by themselves).
 * The component holds no rule: the caller decides what a click does and which tab is active.
 */
import Link from "next/link";
import { useRef, type KeyboardEvent, type ReactNode } from "react";

import styles from "@/components/ui/ui.module.css";

export type TabItem = Readonly<{
  id: string;
  label: ReactNode;
  /** Route tab: rendered as a link to this address. Without it the tab is a button. */
  href?: string;
  /** Accessible name when it must differ from the visible content (for example with a count). */
  ariaLabel?: string;
  /** Count shown after the label, only on the tabs that pass one. */
  badge?: ReactNode;
  /** Hide the badge from screen readers (when the count is announced elsewhere). */
  badgeAriaHidden?: boolean;
}>;

type Props = Readonly<{
  /** Accessible name of the bar (for example "Admin sections"). */
  label: string;
  tabs: readonly TabItem[];
  /** The id of the selected tab; null when none is. */
  activeId: string | null;
  variant?: "nav" | "tablist" | "pressed";
  /** Called for a button tab when it is clicked. Not used by route tabs. */
  onSelect?: (id: string) => void;
  /** Extra class on the bar (it can only add to the bar, so use `flush` to drop the margin). */
  className?: string;
  /** No bottom margin, for a bar that sits inside a toolbar. */
  flush?: boolean;
  /**
   * "page" (default, T-246) is the standard page-level look: one joined segmented group sitting on
   * a thin accent line. "filter" keeps separate buttons for tab groups that act as filters or sit
   * inside a card (status filters with counts, the email steps).
   */
  look?: "page" | "filter";
}>;

/** Renders the bar. */
export default function Tabs({
  label,
  tabs,
  activeId,
  variant = "nav",
  onSelect,
  className,
  flush = false,
  look = "page",
}: Props) {
  const barRef = useRef<HTMLDivElement>(null);
  const barClass = `${styles.tabs} ${look === "page" ? styles.tabsPage : ""} ${flush ? styles.flush : ""} ${className ?? ""}`
    .replace(/\s+/g, " ")
    .trim();
  const tablist = variant === "tablist";
  const pressed = variant === "pressed";

  /** Moves focus to another tab with the arrow keys (tablist only); selection stays manual. */
  function handleKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (!tablist) return;
    const keys = ["ArrowLeft", "ArrowRight", "Home", "End"];
    if (!keys.includes(event.key)) return;
    const items = Array.from(barRef.current?.querySelectorAll<HTMLElement>('[role="tab"]') ?? []);
    if (items.length === 0) return;
    const current = items.indexOf(document.activeElement as HTMLElement);
    let next = current;
    if (event.key === "ArrowRight") next = (current + 1) % items.length;
    if (event.key === "ArrowLeft") next = (current - 1 + items.length) % items.length;
    if (event.key === "Home") next = 0;
    if (event.key === "End") next = items.length - 1;
    event.preventDefault();
    items[next]?.focus();
  }

  const items = tabs.map((tab, index) => {
    const active = tab.id === activeId;
    const content = (
      <>
        {tab.label}
        {tab.badge !== undefined && tab.badge !== null && (
          <span className={styles.tabCount} aria-hidden={tab.badgeAriaHidden || undefined}>
            {tab.badge}
          </span>
        )}
      </>
    );
    if (tab.href) {
      return (
        <Link
          key={tab.id}
          href={tab.href}
          className={styles.tab}
          aria-label={tab.ariaLabel}
          aria-current={active ? "page" : undefined}
        >
          {content}
        </Link>
      );
    }
    // Roving tab stop: only the selected tab (or the first, when none is) is in the Tab order.
    const tabStop = active || (activeId === null && index === 0);
    return (
      <button
        key={tab.id}
        type="button"
        className={styles.tab}
        aria-label={tab.ariaLabel}
        aria-current={active && !pressed ? "page" : undefined}
        {...(tablist
          ? { role: "tab", "aria-selected": active, tabIndex: tabStop ? 0 : -1 }
          : pressed
            ? { "aria-pressed": active }
            : {})}
        onClick={() => onSelect?.(tab.id)}
      >
        {content}
      </button>
    );
  });

  if (tablist) {
    return (
      <div ref={barRef} role="tablist" aria-label={label} className={barClass} onKeyDown={handleKeyDown}>
        {items}
      </div>
    );
  }
  if (pressed) {
    return (
      <div role="group" aria-label={label} className={barClass}>
        {items}
      </div>
    );
  }
  return (
    <nav aria-label={label} className={barClass}>
      {items}
    </nav>
  );
}
