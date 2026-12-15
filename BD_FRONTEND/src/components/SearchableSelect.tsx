"use client";

/**
 * A dropdown with a search box, for long grouped lists such as the import's lead-field choices.
 *
 * Needed so a user can type "first name" and pick that field instead of scrolling a native list of
 * 70+ entries (T-251). The list panel is positioned with `fixed` coordinates so it is not clipped
 * by a scrolling table around the trigger. It only chooses a value; the caller owns the rules.
 */
import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";

import { appZoom } from "@/lib/app-zoom";

/** One choice; `group` puts it under a heading in the list. */
export type SelectOption = Readonly<{ value: string; label: string; group?: string }>;

type Props = Readonly<{
  /** Accessible name of the dropdown button (for example "Field for column 2: Email"). */
  ariaLabel: string;
  value: string;
  options: readonly SelectOption[];
  onChange: (value: string) => void;
}>;

const PANEL_MAX_HEIGHT_PX = 300;

/** Case-insensitive "contains" filter on the option label. */
function matches(option: SelectOption, query: string): boolean {
  return option.label.toLowerCase().includes(query.trim().toLowerCase());
}

/** Dropdown button that opens a searchable, grouped list; Escape or an outside click closes it. */
export default function SearchableSelect({ ariaLabel, value, options, onChange }: Props) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [position, setPosition] = useState<{ top: number; left: number; width: number } | null>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const listId = useId();

  const visible = useMemo(() => options.filter((option) => matches(option, query)), [options, query]);
  const selected = options.find((option) => option.value === value);

  function close() {
    setOpen(false);
    setQuery("");
  }

  function toggle() {
    if (open) {
      close();
      return;
    }
    const rect = buttonRef.current?.getBoundingClientRect();
    if (rect) {
      // Open upwards when there is no room below the button.
      // Rectangles and the window are in unzoomed pixels; the fixed panel is placed in page pixels (T-230).
      const zoom = appZoom();
      const below = (window.innerHeight - rect.bottom) / zoom;
      const top =
        below < PANEL_MAX_HEIGHT_PX + 56
          ? Math.max(8, rect.top / zoom - PANEL_MAX_HEIGHT_PX - 56)
          : rect.bottom / zoom + 4;
      setPosition({ top, left: rect.left / zoom, width: rect.width / zoom });
    }
    setOpen(true);
  }

  function pick(next: string) {
    onChange(next);
    close();
    buttonRef.current?.focus();
  }

  // Close on a click outside, or when the page scrolls (the fixed panel would drift off the button).
  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: MouseEvent) {
      if (!rootRef.current?.contains(event.target as Node)) close();
    }
    function onScroll(event: Event) {
      if (!rootRef.current?.contains(event.target as Node)) close();
    }
    document.addEventListener("mousedown", onPointerDown);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [open]);

  function handleSearchKey(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Escape") {
      close();
      buttonRef.current?.focus();
    } else if (event.key === "Enter") {
      // Enter picks the first match and must not submit a surrounding form.
      event.preventDefault();
      if (visible.length > 0) pick(visible[0].value);
    }
  }

  // A group heading shows above the first visible option of each group.
  const headingFor = (index: number): string | undefined =>
    index === 0 || visible[index].group !== visible[index - 1].group ? visible[index].group : undefined;

  return (
    <div className="searchable-select" ref={rootRef}>
      <button
        ref={buttonRef}
        type="button"
        className="searchable-select-button"
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={toggle}
      >
        <span className="searchable-select-value">{selected?.label ?? ""}</span>
        <span aria-hidden="true">▾</span>
      </button>
      {open && position && (
        <div
          className="searchable-select-panel"
          style={{ top: position.top, left: position.left, width: Math.max(position.width, 240) }}
        >
          <input
            type="search"
            autoFocus
            placeholder="Search fields..."
            aria-label="Search fields"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={handleSearchKey}
          />
          <ul id={listId} role="listbox" aria-label="Matching fields" style={{ maxHeight: PANEL_MAX_HEIGHT_PX }}>
            {visible.length === 0 && <li className="searchable-select-empty">No matching field</li>}
            {visible.map((option, index) => {
              const heading = headingFor(index);
              return (
                <li key={option.value} role="presentation">
                  {heading && <div className="searchable-select-group">{heading}</div>}
                  <button
                    type="button"
                    role="option"
                    aria-selected={option.value === value}
                    className="searchable-select-option"
                    onClick={() => pick(option.value)}
                  >
                    {option.label}
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}
