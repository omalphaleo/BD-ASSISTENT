"use client";

/**
 * The admin-only "Add" menu button of the Knowledge base page (T-610, website option T-613).
 *
 * Needed so an admin has ONE primary action for everything that adds knowledge (T-619): "Write an
 * item", "Upload document" and "Import from website", each with a one-line hint. It
 * only opens the matching dialog; it holds no rule and is not rendered for reps. Keyboard: the
 * arrow keys, Home and End move between options, Escape closes the menu and puts focus back on
 * the button, Tab closes it, and a click elsewhere closes it.
 */
import { useEffect, useId, useRef, useState } from "react";

import styles from "./KnowledgeSources.module.css";

import Button from "@/components/ui/Button";

/** One option: its label, its hint and what choosing it does. */
type MenuOption = Readonly<{ label: string; hint: string; action: () => void }>;

/** Renders the button and its three options, in a fixed order. */
export default function KnowledgeAddMenu({
  onWrite,
  onUpload,
  onImportWebsite,
}: Readonly<{
  onWrite: () => void;
  onUpload: () => void;
  onImportWebsite: () => void;
}>) {
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const idBase = useId();

  const options: readonly MenuOption[] = [
    { label: "Write an item", hint: "Write a single fact", action: onWrite },
    { label: "Upload document", hint: "PDF, DOCX, TXT or MD", action: onUpload },
    { label: "Import from website", hint: "Read your public website", action: onImportWebsite },
  ];

  useEffect(() => {
    if (!open) return;
    itemRefs.current[0]?.focus();
    function onPointerDown(event: MouseEvent) {
      if (!wrapRef.current?.contains(event.target as Node)) setOpen(false);
    }
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [open]);

  function close(returnFocus: boolean) {
    setOpen(false);
    if (returnFocus) buttonRef.current?.focus();
  }

  function choose(action: () => void) {
    // T-651: focus goes back to the Add button first, so the dialog the action opens remembers it
    // and returns focus there when it closes (the menu item that had focus is about to unmount).
    close(true);
    action();
  }

  function onMenuKeyDown(event: React.KeyboardEvent) {
    const items = itemRefs.current.filter((item): item is HTMLButtonElement => item !== null);
    const current = items.indexOf(document.activeElement as HTMLButtonElement);
    const moves: Record<string, number> = {
      ArrowDown: (current + 1) % items.length,
      ArrowUp: (current - 1 + items.length) % items.length,
      Home: 0,
      End: items.length - 1,
    };
    if (event.key in moves) {
      event.preventDefault();
      items[moves[event.key]]?.focus();
    } else if (event.key === "Escape") {
      event.stopPropagation();
      close(true);
    } else if (event.key === "Tab") {
      close(false);
    }
  }

  return (
    <div className={styles.menuWrap} ref={wrapRef}>
      <Button
        ref={buttonRef}
        variant="primary"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown" && !open) {
            event.preventDefault();
            setOpen(true);
          }
        }}
      >
        Add ▾
      </Button>
      {open && (
        <div className={styles.menu} role="menu" aria-label="Add knowledge" onKeyDown={onMenuKeyDown}>
          {options.map((option, index) => (
            <button
              key={option.label}
              ref={(element) => {
                itemRefs.current[index] = element;
              }}
              className={styles.menuItem}
              type="button"
              role="menuitem"
              aria-label={option.label}
              aria-describedby={`${idBase}-${index}`}
              onClick={() => choose(option.action)}
            >
              <span className={styles.menuLabel}>{option.label}</span>
              <span id={`${idBase}-${index}`} className={styles.menuHint}>
                {option.hint}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
