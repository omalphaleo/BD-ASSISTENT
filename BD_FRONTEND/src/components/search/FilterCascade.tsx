"use client";

/**
 * The cascading "Filter by" menu of the Leads filter panel (T-220).
 *
 * Needed so the ten-section folding list becomes a compact trigger: "Filter by" opens a flyout of
 * the filter categories to the right of the panel, and a category that has options opens a second
 * flyout beside it (the reference: a parent list with right-pointing chevrons, the open item
 * highlighted, white cards with a soft shadow). It only arranges what it is given: each category's
 * options come from the caller (the same lists, selection state and handlers as before), so
 * selecting applies exactly as today. The flyouts are rendered in a portal with `position: fixed`,
 * so the panel's scrolling box cannot clip them. Below 1024px, or when there is no room to the
 * right, the same categories become an inline accordion inside the panel.
 * Keyboard: Up/Down move, Right/Enter open a category, Left/Escape close it (Escape on the first
 * list closes the menu), Enter ticks an option; a click outside closes everything.
 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";

import styles from "@/components/search/search.module.css";
import { appZoom, designZoom, scaledBreakpoint } from "@/lib/app-zoom";

/** One category of the menu; `content` is its option list (a CheckboxList). */
export type CascadeCategory = Readonly<{
  id: string;
  title: string;
  /** How many options are ticked; shown as a small count. */
  selectedCount: number;
  content: ReactNode;
}>;

/**
 * Width of both flyouts in pixels at 100% zoom (the category menu and the option list, T-624/T-625:
 * the same width, so the pair covers as little of the table as possible; a long option ends in an
 * ellipsis), divided by the page zoom to get page pixels, and the gap between them in page pixels.
 */
const FLYOUT_WIDTH_100 = 240;
const FLYOUT_GAP = 4;
/** Below this window width the menu is an inline accordion. */
const FLYOUT_MIN_WINDOW = 1024;

type Position = Readonly<{ left: number; top: number; maxHeight: number; maxWidth?: number }>;

/**
 * Keeps a flyout inside the window vertically: it starts at `top`, scrolls inside when too tall.
 * `left` and `top` come from element rectangles (unzoomed pixels); the result is in page pixels
 * (divided by the page zoom, T-230) because the flyout is `position: fixed` inside the zoomed page.
 */
function place(left: number, top: number, zoom: number): Position {
  const windowHeight = window.innerHeight / zoom;
  const localTop = top / zoom;
  const clampedTop = Math.max(8, Math.min(localTop, windowHeight - 160));
  return { left: left / zoom, top: clampedTop, maxHeight: windowHeight - clampedTop - 12 };
}

/** Renders the trigger button and, when open, the flyouts or the accordion. */
export default function FilterCascade({
  label,
  open,
  onToggleOpen,
  categories,
  bodyId,
}: Readonly<{
  label: string;
  open: boolean;
  onToggleOpen: () => void;
  categories: readonly CascadeCategory[];
  bodyId: string;
}>) {
  const [activeId, setActiveId] = useState<string | null>(null);
  const [inline, setInline] = useState(false);
  const [menuPos, setMenuPos] = useState<Position | null>(null);
  const [childPos, setChildPos] = useState<Position | null>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLUListElement>(null);
  const childRef = useRef<HTMLDivElement>(null);
  const itemRefs = useRef(new Map<string, HTMLButtonElement>());

  const active = categories.find((category) => category.id === activeId) ?? null;

  /** Measures where the flyouts go, and whether there is room for them at all. */
  const measure = useCallback(() => {
    const trigger = triggerRef.current;
    if (!trigger) return;
    const panel = trigger.closest("section") ?? trigger;
    const zoom = appZoom();
    const panelRect = panel.getBoundingClientRect();
    const flyoutWidth = FLYOUT_WIDTH_100 / designZoom();
    const roomForTwo =
      (window.innerWidth - panelRect.right) / zoom >=
      2 * flyoutWidth + 3 * FLYOUT_GAP;
    const flyouts = window.innerWidth >= scaledBreakpoint(FLYOUT_MIN_WINDOW) && roomForTwo;
    setInline(!flyouts);
    if (!flyouts) return;
    setMenuPos(place(panelRect.right + FLYOUT_GAP * zoom, trigger.getBoundingClientRect().top, zoom));
    const item = activeId ? itemRefs.current.get(activeId) : null;
    const menu = menuRef.current;
    if (item && menu) {
      const childLeft = menu.getBoundingClientRect().right + FLYOUT_GAP * zoom;
      // Never wider than the category menu and never past the right edge of the window.
      const room = (window.innerWidth - childLeft) / zoom - 12;
      setChildPos({
        ...place(childLeft, item.getBoundingClientRect().top, zoom),
        maxWidth: Math.min(flyoutWidth, room),
      });
    } else {
      setChildPos(null);
    }
  }, [activeId]);

  useLayoutEffect(() => {
    if (!open) return;
    measure();
  }, [open, activeId, measure]);

  useEffect(() => {
    if (!open) return;
    // The flyouts are fixed, so they follow the trigger when the window or any scroller moves.
    window.addEventListener("resize", measure);
    window.addEventListener("scroll", measure, true);
    return () => {
      window.removeEventListener("resize", measure);
      window.removeEventListener("scroll", measure, true);
    };
  }, [open, measure]);

  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: MouseEvent) {
      const target = event.target as Node;
      const inside = [triggerRef.current, menuRef.current, childRef.current].some((node) => node?.contains(target));
      if (!inside && !inline) {
        setActiveId(null);
        onToggleOpen();
      }
    }
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [open, inline, onToggleOpen]);

  function closeMenu() {
    setActiveId(null);
    onToggleOpen();
    triggerRef.current?.focus();
  }

  function focusItem(id: string) {
    itemRefs.current.get(id)?.focus();
  }

  function openChild(id: string) {
    setActiveId(id);
    // Move focus into the child list once it has rendered.
    requestAnimationFrame(() => {
      const first = childRef.current?.querySelector<HTMLElement>("input, button, select");
      first?.focus();
    });
  }

  function onMenuKeyDown(event: KeyboardEvent<HTMLUListElement>) {
    const index = categories.findIndex((category) => category.id === document.activeElement?.getAttribute("data-cat"));
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      const next = categories[(index + step + categories.length) % categories.length];
      if (next) focusItem(next.id);
    } else if (event.key === "ArrowRight" && index >= 0) {
      event.preventDefault();
      openChild(categories[index].id);
    } else if (event.key === "ArrowLeft" || event.key === "Escape") {
      event.preventDefault();
      if (activeId && event.key === "ArrowLeft") setActiveId(null);
      else closeMenu();
    }
  }

  function onChildKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const target = event.target as HTMLElement;
    const typing = target instanceof HTMLInputElement && target.type !== "checkbox";
    // Escape in a text box first clears it (the box's own handler); an empty box lets Escape close.
    if (event.key === "Escape" && typing && (target as HTMLInputElement).value !== "") return;
    if (event.key === "Escape" || (event.key === "ArrowLeft" && !typing)) {
      event.preventDefault();
      event.stopPropagation();
      const id = activeId;
      setActiveId(null);
      if (id) requestAnimationFrame(() => focusItem(id));
    } else if (event.key === "Enter" && target instanceof HTMLInputElement && target.type === "checkbox") {
      // Space ticks a checkbox natively; Enter does the same here.
      event.preventDefault();
      target.click();
    }
  }

  const chevron = (
    <svg className={styles.cascadeChevron} width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M6 3l5 5-5 5" />
    </svg>
  );

  const items = categories.map((category) => (
    <li key={category.id} role="none">
      <button
        type="button"
        role={inline ? undefined : "menuitem"}
        data-cat={category.id}
        ref={(node) => {
          if (node) itemRefs.current.set(category.id, node);
          else itemRefs.current.delete(category.id);
        }}
        className={`${styles.cascadeItem} ${activeId === category.id ? styles.cascadeItemActive : ""}`}
        aria-haspopup={inline ? undefined : "true"}
        aria-expanded={activeId === category.id}
        onMouseEnter={inline ? undefined : () => setActiveId(category.id)}
        onClick={() => (activeId === category.id && inline ? setActiveId(null) : openChild(category.id))}
      >
        <span>{category.title}</span>
        {category.selectedCount > 0 && <span className={styles.cascadeCount}>{category.selectedCount}</span>}
        <span className={inline && activeId === category.id ? styles.cascadeChevronDown : undefined}>{chevron}</span>
      </button>
      {inline && activeId === category.id && (
        <div className={styles.cascadeInline} onKeyDown={onChildKeyDown}>
          {category.content}
        </div>
      )}
    </li>
  ));

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        className={styles.cascadeTrigger}
        aria-expanded={open}
        aria-controls={bodyId}
        onClick={() => {
          setActiveId(null);
          onToggleOpen();
        }}
      >
        <span>{label}</span>
        <span className={open && inline ? styles.cascadeChevronDown : undefined}>{chevron}</span>
      </button>

      {open && inline && (
        <ul id={bodyId} className={styles.cascadeAccordion}>
          {items}
        </ul>
      )}

      {open &&
        !inline &&
        menuPos &&
        createPortal(
          <>
            <ul
              id={bodyId}
              ref={menuRef}
              role="menu"
              aria-label={label}
              className={styles.cascadeFlyout}
              style={{ left: menuPos.left, top: menuPos.top, maxHeight: menuPos.maxHeight, width: FLYOUT_WIDTH_100 / designZoom() }}
              onKeyDown={onMenuKeyDown}
            >
              {items}
            </ul>
            {active && childPos && (
              <div
                ref={childRef}
                role="group"
                aria-label={active.title}
                className={`${styles.cascadeFlyout} ${styles.cascadeChild}`}
                style={{ left: childPos.left, top: childPos.top, maxHeight: childPos.maxHeight, maxWidth: childPos.maxWidth }}
                onKeyDown={onChildKeyDown}
              >
                {active.content}
              </div>
            )}
          </>,
          document.body,
        )}
    </>
  );
}
