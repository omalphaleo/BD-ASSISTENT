"use client";

/**
 * Data loading hooks for the Leads search screen (task M3-A3).
 *
 * Needed so the screen only describes what it wants (scope, filters, order and page) and gets
 * back the rows, the total and a loading or error state. Calls the generated API client; holds
 * no rule. Results are hidden immediately when switching between owners' scopes or Assigned
 * status filters, so rows never remain visible under a different scope/filter selection.
 */
import { useEffect, useState } from "react";

import {
  getFilterOptionsSearchFilterOptionsGet,
  searchAssignedLeadsSearchAssignedPost,
  searchLeadsSearchLeadsPost,
} from "@/lib/api/sdk.gen";
import type {
  AssignedSearchResponse,
  FilterOptionsResponse,
  SearchResponse,
  SortDirection,
  SortField,
} from "@/lib/api/types.gen";
import type { FilterSet } from "@/lib/search/filters";
import { PAGE_SIZE, describeSearchFailure } from "@/lib/search/format";

export type SearchScope = "all" | "assigned";
export type AssignedStatusFilter = "all" | "done" | "pending";

/** What to search for and which page to show. */
export type SearchQuery = Readonly<{
  scope: SearchScope;
  status: AssignedStatusFilter;
  filters: FilterSet;
  sort: SortField;
  direction: SortDirection;
  offset: number;
  /** Results per page; defaults to PAGE_SIZE. */
  pageSize?: number;
  /** Bumped by the screen to force a reload with the same query (the "Retry" button). */
  reloadCount: number;
}>;

type SearchData = SearchResponse | AssignedSearchResponse;

type Loaded = Readonly<{
  key: string;
  scope: SearchScope;
  status: AssignedStatusFilter;
  data: SearchData | null;
  error: string | null;
}>;

/**
 * Loads one page of results whenever the query changes.
 *
 * Returns the current page (null until the first answer), the error text of the latest request
 * (null when it worked) and whether the data on screen is out of date.
 */
export function useSearchResults(query: SearchQuery) {
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const key = JSON.stringify(query);

  useEffect(() => {
    let cancelled = false;
    // `query` is a new object on every render, so the effect depends on its serialized `key`
    // alone (otherwise it would re-run, and re-send the search, after every render). The query
    // is read back from the key so the effect uses exactly what the key describes.
    const current = JSON.parse(key) as SearchQuery;
    async function load() {
      const body = {
        filters: current.filters,
        sort: current.sort,
        direction: current.direction,
        limit: current.pageSize ?? PAGE_SIZE,
        offset: current.offset,
      };
      const result =
        current.scope === "assigned"
          ? await searchAssignedLeadsSearchAssignedPost({
              body: { ...body, status: current.status },
            })
          : await searchLeadsSearchLeadsPost({ body });
      if (cancelled) return; // a newer request replaced this one
      setLoaded({
        key,
        scope: current.scope,
        status: current.status,
        data: result.data ?? null,
        error: result.data ? null : describeSearchFailure(result.response?.status),
      });
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [key]);

  const sameScopeAndStatus =
    loaded?.scope === query.scope &&
    (query.scope === "all" || loaded?.status === query.status);
  return {
    data: sameScopeAndStatus ? loaded?.data ?? null : null,
    error: sameScopeAndStatus ? loaded?.error ?? null : null,
    loading: loaded?.key !== key,
  };
}

/**
 * Loads the filter checkbox values once. If they cannot be loaded the panel simply offers no
 * checkboxes; typed filters (titles, company names, revenue) still work.
 */
export function useFilterOptions(): FilterOptionsResponse | null {
  const [options, setOptions] = useState<FilterOptionsResponse | null>(null);

  useEffect(() => {
    let cancelled = false;
    void getFilterOptionsSearchFilterOptionsGet().then((result) => {
      if (!cancelled && result.data) setOptions(result.data);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  return options;
}
