"use client";

/**
 * Version history of one content setting, with restore for admins (task M4-A5, D-112, D-113).
 *
 * Needed so every BD user can see how the voice, a profile or a structure changed over time
 * (version number, date and the values at that version), and so an admin can pick any earlier
 * version (V1, V2, V3...) and make it the current wording. It loads on demand, when the person
 * opens it, and is reloaded when `refreshKey` changes (after a save or a restore). The author
 * is deliberately not shown: version rows carry only a user id and non-admins cannot look
 * names up. A restore button appears only when the host passes `onRestore` (admins); it asks
 * for a second click, and the server still decides who may restore.
 *
 * T-248: with `flyout` (used by the segment profile dialog only) the list does not expand inside
 * the host. It opens as a white card beside the dialog (the cascading pattern of the Leads Filter
 * by menu): panel 1 lists the versions, panel 2 shows the chosen version's text read-only with the
 * same restore button. The panels are portal siblings of the dialog, placed from its bounding box,
 * to its right (or left when there is no room); below 900px wide they fall back to the inline list.
 */
import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { createPortal } from "react-dom";

import type { ConfigVersionListResponse } from "@/lib/content/api";
import { buildVersionRows, formatDateTime, PROFILE_FIELDS } from "@/lib/content/config";
import { useLoad, type LoadResult } from "@/lib/content/useLoad";
import { appZoom, designZoom, scaledBreakpoint } from "@/lib/app-zoom";

/** Restore cell of one row: a button, then "Confirm restore" / "Cancel" on the second step. T-595: also used by the profile editor's history column. */
export function RestoreCell({
  number,
  isCurrent,
  busy,
  onRestore,
}: Readonly<{
  number: number;
  isCurrent: boolean;
  busy: boolean;
  onRestore: (versionNumber: number) => void;
}>) {
  const [asking, setAsking] = useState(false);
  // The server says which version equals the live wording; restoring it would change nothing.
  if (isCurrent) return <span className="muted">Current</span>;
  if (!asking) {
    return (
      <button
        className="button button-secondary"
        type="button"
        disabled={busy}
        onClick={() => setAsking(true)}
      >
        {`Restore v${number}`}
      </button>
    );
  }
  return (
    <span className="row-actions" role="group" aria-label={`Confirm restore of v${number}`}>
      <button
        className="button"
        type="button"
        disabled={busy}
        onClick={() => {
          setAsking(false);
          onRestore(number);
        }}
      >
        {`Confirm restore v${number}`}
      </button>
      <button className="button button-secondary" type="button" onClick={() => setAsking(false)}>
        Cancel
      </button>
    </span>
  );
}

/** The list itself; mounted only while the history is open, so it loads only then. */
function VersionList({
  load,
  refreshKey,
  onRestore,
  busy,
}: Readonly<{
  load: () => Promise<LoadResult<ConfigVersionListResponse>>;
  refreshKey: string;
  onRestore?: (versionNumber: number) => void;
  busy: boolean;
}>) {
  const { data, error, loading } = useLoad(load, refreshKey);
  if (loading) return <p aria-live="polite">Loading history…</p>;
  if (error) {
    return (
      <p className="notice notice-error" role="alert">
        {error}
      </p>
    );
  }
  const versions = data?.versions ?? [];
  if (versions.length === 0) {
    return <p>No changes yet: this is still the original default.</p>;
  }
  return (
    <table className="data-table version-table">
      <thead>
        <tr>
          <th scope="col">Version</th>
          <th scope="col">Date</th>
          <th scope="col">What changed</th>
          {onRestore && <th scope="col">Restore</th>}
        </tr>
      </thead>
      <tbody>
        {buildVersionRows(versions).map((row) => (
          <tr key={row.number}>
            <th scope="row" className="version-number">
              v{row.number}
            </th>
            <td className="version-date">{formatDateTime(row.createdAt)}</td>
            <td>
              {row.changes.length === 0 ? (
                <span className="muted">Reset to the default (no text)</span>
              ) : (
                <dl className="version-changes">
                  {row.changes.map((change) => (
                    <div key={change.label}>
                      <dt>{change.label}</dt>
                      <dd>{change.value}</dd>
                    </div>
                  ))}
                </dl>
              )}
            </td>
            {onRestore && (
              <td>
                <RestoreCell
                  number={row.number}
                  isCurrent={row.number === data?.current_version}
                  busy={busy}
                  onRestore={onRestore}
                />
              </td>
            )}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/**
 * Sizes in screen pixels (divided by the page zoom to get page pixels): the list box, the smallest
 * details box and the gap between the boxes (the row fills the content area beside the sidebar); below
 * `FLYOUT_MIN_WINDOW` the history stays inline.
 */
const LIST_SCREEN_PX = 320;
const DETAIL_MIN_SCREEN_PX = 480;
const GAP_SCREEN_PX = 12;
const HEIGHT_WINDOW_SHARE = 0.85;
const FLYOUT_MIN_WINDOW = 1100;
const SLIDE_MS = 150;

type FlyoutLayout = Readonly<{
  mode: "group" | "inline";
  top: number;
  height: number;
  listLeft: number;
  listWidth: number;
  detailLeft: number;
  detailWidth: number;
  /** Where the details box starts and how wide it is while the list box is hidden (a version is open). */
  soloDetailLeft: number;
  soloDetailWidth: number;
  /** Page pixels the dialog slides left to reach the far left of the group. */
  dialogShift: number;
}>;

const INLINE_LAYOUT: FlyoutLayout = {
  mode: "inline",
  top: 0,
  height: 0,
  listLeft: 0,
  listWidth: 0,
  detailLeft: 0,
  detailWidth: 0,
  soloDetailLeft: 0,
  soloDetailWidth: 0,
  dialogShift: 0,
};

/** Window width below which the sidebar is a drawer (see globals.css) and does not take room. */
const DRAWER_BREAKPOINT = 1024;

/** The dialog element that holds `anchor`. */
function dialogOf(anchor: HTMLElement | null): HTMLElement | null {
  return anchor?.closest<HTMLElement>('[role="dialog"]') ?? null;
}

/**
 * Lays the boxes in one row: the dialog at the far left (it slides there), then the list, then the
 * details box with all the width that is left. The row starts 12px right of the sidebar (measured
 * from the sidebar itself, so a hidden or resized sidebar is honoured; 12px from the window edge
 * when the sidebar is a drawer) and ends 12px before the window's right edge; every box is 85% of
 * the window high. While a version is open the list is hidden and the details box takes its width
 * (`soloDetail*`). Falls back to inline when the window is narrow or the details box would be
 * smaller than its minimum.
 */
function measureFlyouts(anchor: HTMLElement | null, shift: number): FlyoutLayout {
  const dialog = dialogOf(anchor);
  if (!dialog || window.innerWidth < scaledBreakpoint(FLYOUT_MIN_WINDOW)) return INLINE_LAYOUT;
  const zoom = appZoom();
  const box = dialog.getBoundingClientRect();
  const dialogWidth = box.width / zoom;
  const list = LIST_SCREEN_PX / designZoom();
  const gap = GAP_SCREEN_PX / designZoom();
  const sidebar = document.querySelector<HTMLElement>(".app-sidebar");
  const sidebarRight =
    sidebar && window.innerWidth >= scaledBreakpoint(DRAWER_BREAKPOINT) ? sidebar.getBoundingClientRect().right / zoom : 0;
  const groupLeft = sidebarRight + gap;
  const groupRight = window.innerWidth / zoom - gap;
  const detailWidth = groupRight - groupLeft - dialogWidth - list - 2 * gap;
  if (detailWidth < DETAIL_MIN_SCREEN_PX / designZoom()) return INLINE_LAYOUT;
  // The dialog's natural (centred) left is its current left minus the slide already applied.
  const naturalLeft = box.left / zoom - shift;
  const listLeft = groupLeft + dialogWidth + gap;
  return {
    mode: "group",
    top: box.top / zoom,
    height: box.height / zoom,
    listLeft,
    listWidth: list,
    detailLeft: listLeft + list + gap,
    detailWidth,
    soloDetailLeft: listLeft,
    soloDetailWidth: detailWidth + list + gap,
    dialogShift: groupLeft - naturalLeft,
  };
}

/** One line of text for a version row: its first change, whitespace flattened. */
function previewOf(changes: readonly { label: string; value: string }[]): string {
  const first = changes[0];
  return first ? `${first.label}: ${first.value}`.replace(/\s+/g, " ") : "";
}

/** Panel 1 (the versions) and panel 2 (the chosen version), both fixed beside the dialog. */
function VersionFlyouts({
  layout,
  load,
  refreshKey,
  onRestore,
  busy,
  onClose,
}: Readonly<{
  layout: FlyoutLayout;
  load: () => Promise<LoadResult<ConfigVersionListResponse>>;
  refreshKey: string;
  onRestore?: (versionNumber: number) => void;
  busy: boolean;
  onClose: () => void;
}>) {
  const { data, error, loading } = useLoad(load, refreshKey);
  const [selected, setSelected] = useState<number | null>(null);
  const rowRefs = useRef(new Map<number, HTMLButtonElement>());
  const headingRef = useRef<HTMLHeadingElement>(null);
  const rows = buildVersionRows(data?.versions ?? []);
  const chosenRow = rows.find((row) => row.number === selected) ?? null;
  // The fields of a version in the dialog's order (unknown fields last).
  const fieldOrder = PROFILE_FIELDS.map((field) => field.name.replaceAll("_", " "));
  const orderOf = (label: string) => {
    const index = fieldOrder.indexOf(label);
    return index === -1 ? fieldOrder.length : index;
  };
  const chosen = chosenRow && {
    ...chosenRow,
    changes: [...chosenRow.changes].sort((a, b) => orderOf(a.label) - orderOf(b.label)),
  };

  // Focus goes into panel 1 when it opens (the first row once the list has loaded).
  const firstNumber = rows[0]?.number;
  useEffect(() => {
    if (firstNumber !== undefined) rowRefs.current.get(firstNumber)?.focus();
  }, [firstNumber]);

  // Opening a version hides the list box; focus moves to the details heading.
  useEffect(() => {
    if (selected !== null) headingRef.current?.focus();
  }, [selected]);

  /** Back to the list: shows it again and puts focus on the entry that was open. */
  function showAllVersions() {
    const number = selected;
    setSelected(null);
    if (number !== null) requestAnimationFrame(() => rowRefs.current.get(number)?.focus());
  }

  // Escape closes the top-most panel first (details, then the list), before the dialog sees it.
  useEffect(() => {
    function onKey(event: globalThis.KeyboardEvent) {
      if (event.key !== "Escape") return;
      event.stopPropagation();
      event.preventDefault();
      if (selected !== null) {
        const number = selected;
        setSelected(null);
        requestAnimationFrame(() => rowRefs.current.get(number)?.focus());
      } else {
        onClose();
      }
    }
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, [selected, onClose]);

  function onListKeyDown(event: KeyboardEvent<HTMLUListElement>) {
    const numbers = rows.map((row) => row.number);
    const current = numbers.indexOf(Number(document.activeElement?.getAttribute("data-version")));
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      const next = numbers[(current + step + numbers.length) % numbers.length];
      if (next !== undefined) rowRefs.current.get(next)?.focus();
    } else if (event.key === "ArrowRight" && current >= 0) {
      event.preventDefault();
      setSelected(numbers[current]);
    } else if (event.key === "ArrowLeft") {
      event.preventDefault();
      setSelected(null);
    }
  }

  const detailOnly = chosen !== null;
  const listStyle = { left: layout.listLeft, top: layout.top, height: layout.height, width: layout.listWidth };
  const detailStyle = {
    left: detailOnly ? layout.soloDetailLeft : layout.detailLeft,
    top: layout.top,
    height: layout.height,
    width: detailOnly ? layout.soloDetailWidth : layout.detailWidth,
  };
  return createPortal(
    <>
      {!detailOnly && (
      <div className="history-flyout" style={listStyle} role="region" aria-label="Version history">
        {loading && <p aria-live="polite">Loading history…</p>}
        {error && (
          <p className="notice notice-error" role="alert">
            {error}
          </p>
        )}
        {!loading && !error && rows.length === 0 && <p>No changes yet: this is still the original default.</p>}
        {rows.length > 0 && (
          <ul className="history-flyout-list" onKeyDown={onListKeyDown}>
            {rows.map((row) => (
              <li key={row.number}>
                <button
                  type="button"
                  data-version={row.number}
                  ref={(node) => {
                    if (node) rowRefs.current.set(row.number, node);
                    else rowRefs.current.delete(row.number);
                  }}
                  className={`history-flyout-row${selected === row.number ? " history-flyout-row-active" : ""}`}
                  aria-expanded={selected === row.number}
                  onClick={() => setSelected(row.number)}
                >
                  <span className="history-flyout-text">
                    <span className="history-flyout-head">
                      <strong>v{row.number}</strong>
                      <span className="history-flyout-date">{formatDateTime(row.createdAt)}</span>
                    </span>
                    <span className="history-flyout-preview">
                      {row.changes.length === 0 ? "Reset to the default (no text)" : previewOf(row.changes)}
                    </span>
                  </span>
                  {row.changes.length > 0 && (
                    <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                      <path d="M6 3l5 5-5 5" />
                    </svg>
                  )}
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      )}
      {chosen && (
        <div
          className="history-flyout"
          style={detailStyle}
          role="region"
          aria-label={`Version ${chosen.number}`}
          onKeyDown={(event) => {
            if (event.key === "ArrowLeft") showAllVersions();
          }}
        >
          <div className="history-flyout-header">
            <button type="button" className="history-flyout-back" onClick={showAllVersions}>
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M10 3L5 8l5 5" />
              </svg>
              All versions
            </button>
          </div>
          <h3 className="history-flyout-title" ref={headingRef} tabIndex={-1}>
            v{chosen.number} · {formatDateTime(chosen.createdAt)}
          </h3>
          <div className="history-flyout-body history-flyout-detail">
            {chosen.changes.length === 0 ? (
              <span className="muted">Reset to the default (no text)</span>
            ) : (
              <dl className="version-changes">
                {chosen.changes.map((change) => (
                  <div key={change.label}>
                    <dt>{change.label}</dt>
                    <dd>{change.value}</dd>
                  </div>
                ))}
              </dl>
            )}
          </div>
          {onRestore && (
            <div className="history-flyout-footer">
              <RestoreCell
                number={chosen.number}
                isCurrent={chosen.number === data?.current_version}
                busy={busy}
                onRestore={onRestore}
              />
            </div>
          )}
        </div>
      )}
    </>,
    document.body,
  );
}

/** Renders a "Show history" toggle and, when open, the list of versions, newest first. */
export default function VersionHistory({
  load,
  refreshKey,
  inline = false,
  flyout = false,
  onRestore,
  busy = false,
}: Readonly<{
  /** Opens the history as panels beside the host dialog instead of expanding inline (T-248). */
  flyout?: boolean;
  load: () => Promise<LoadResult<ConfigVersionListResponse>>;
  refreshKey: string;
  /** Admin only: makes the given version the current wording; omit to keep the list read-only. */
  onRestore?: (versionNumber: number) => void;
  /** True while a save or restore is running, so the restore buttons are disabled. */
  busy?: boolean;
  /**
   * True when the host puts this in a flex footer row (T-179): the toggle joins the row, pushed
   * to the right, and the opened list takes its own full-width line below.
   */
  inline?: boolean;
}>) {
  const [open, setOpen] = useState(false);
  const [layout, setLayout] = useState<FlyoutLayout | null>(null);
  const toggleRef = useRef<HTMLButtonElement>(null);

  // Flyout mode: three boxes in a row. The dialog is made 85% of the window high and slides to the
  // far left of the group; everything is put back when the history closes (T-249).
  useLayoutEffect(() => {
    if (!flyout || !open) return;
    const dialog = dialogOf(toggleRef.current);
    if (!dialog) return;
    const zoom = appZoom();
    const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    let shift = 0;
    function place() {
      if (!dialog) return;
      if (window.innerWidth >= scaledBreakpoint(FLYOUT_MIN_WINDOW)) {
        dialog.style.height = `${(window.innerHeight * HEIGHT_WINDOW_SHARE) / zoom}px`;
      }
      const next = measureFlyouts(toggleRef.current, shift);
      if (next.mode === "group") {
        shift = next.dialogShift;
        dialog.style.transition = reduce ? "none" : `transform ${SLIDE_MS}ms ease`;
        dialog.style.transform = `translateX(${shift}px)`;
      } else {
        shift = 0;
        dialog.style.height = "";
        dialog.style.transform = "";
      }
      setLayout(next);
    }
    place();
    window.addEventListener("resize", place);
    return () => {
      window.removeEventListener("resize", place);
      dialog.style.height = "";
      dialog.style.transform = "";
      dialog.style.transition = "";
    };
  }, [flyout, open]);

  function closeFlyouts() {
    setOpen(false);
    toggleRef.current?.focus();
  }

  const toggle = (
    <button
      ref={toggleRef}
      className={inline ? "button button-secondary history-toggle" : "button button-secondary"}
      type="button"
      aria-expanded={flyout ? open : undefined}
      onClick={() => setOpen(!open)}
    >
      {open ? "Hide history" : "Show history"}
    </button>
  );
  if (flyout) {
    return (
      <>
        {toggle}
        {open && layout?.mode === "inline" && (
          <div className="history-panel">
            <VersionList load={load} refreshKey={refreshKey} onRestore={onRestore} busy={busy} />
          </div>
        )}
        {open && layout?.mode === "group" && (
          <VersionFlyouts
            layout={layout}
            load={load}
            refreshKey={refreshKey}
            onRestore={onRestore}
            busy={busy}
            onClose={closeFlyouts}
          />
        )}
      </>
    );
  }
  if (inline) {
    return (
      <>
        {toggle}
        {open && (
          <div className="history-panel">
            <VersionList load={load} refreshKey={refreshKey} onRestore={onRestore} busy={busy} />
          </div>
        )}
      </>
    );
  }
  return (
    <div>
      {toggle}
      {open && <VersionList load={load} refreshKey={refreshKey} onRestore={onRestore} busy={busy} />}
    </div>
  );
}
