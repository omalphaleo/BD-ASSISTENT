"use client";

/**
 * Remembers the review list's view (status card, search text, sort, open rows) for the browser tab.
 *
 * Needed so going into a draft and coming back with the browser's Back button, or the Review menu,
 * finds the list as it was left: the same filters and the same panels open. Stored in
 * `sessionStorage` (this tab only, gone when the tab closes), never on the server. Presentation
 * only; it holds no rule and reads nothing but its own saved view.
 */
import { useCallback, useEffect, useState } from "react";

/** The saved view. `openIds` is null until the person first opens or closes a panel (defaults apply). */
export type ReviewView = Readonly<{
  status: string;
  query: string;
  openIds: readonly string[] | null;
  /** The chosen "Sort by" option (see lib/review/campaign-rows.ts). */
  sort: string;
}>;

const EMPTY_VIEW: ReviewView = { status: "all", query: "", openIds: null, sort: "recent" };

/** Reads a saved view; anything missing or malformed gives the empty view. */
function readView(key: string): ReviewView {
  if (typeof window === "undefined") return EMPTY_VIEW;
  try {
    const raw = window.sessionStorage.getItem(key);
    if (!raw) return EMPTY_VIEW;
    const value = JSON.parse(raw) as Partial<ReviewView>;
    return {
      status: typeof value.status === "string" ? value.status : "all",
      query: typeof value.query === "string" ? value.query : "",
      openIds: Array.isArray(value.openIds) ? value.openIds.filter((id) => typeof id === "string") : null,
      sort: typeof value.sort === "string" ? value.sort : "recent",
    };
  } catch {
    // Storage blocked or corrupt: start fresh rather than fail the page.
    return EMPTY_VIEW;
  }
}

/** The view plus a merge-style setter; every change is saved under `storageKey`. */
export function useReviewView(storageKey: string): [ReviewView, (patch: Partial<ReviewView>) => void] {
  const [view, setView] = useState<ReviewView>(() => readView(storageKey));

  useEffect(() => {
    try {
      window.sessionStorage.setItem(storageKey, JSON.stringify(view));
    } catch {
      // Saving is a convenience; a full or blocked storage must not break the list.
    }
  }, [storageKey, view]);

  const update = useCallback((patch: Partial<ReviewView>) => setView((current) => ({ ...current, ...patch })), []);
  return [view, update];
}
