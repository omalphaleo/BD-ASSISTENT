"use client";

/**
 * The Leads search screen (task M3-A3, milestone/m3.md section 19).
 *
 * Needed so BD can find leads by industry, size, place, title, technology, revenue, funding,
 * Salesforce use and status flags, and pick some or all of them (D-024, D-025, D-106). It joins
 * the filter panel, chips, results table, pager and selection bar. Reps can switch to a backend-
 * scoped Assigned view with Done/Pending contact-history filters. It decides nothing: the server
 * builds the query, hides opted-out leads by default and attaches the badges. admins
 * can assign selected leads to an active rep through the existing bulk endpoint. Filters, order,
 * page and selection live in page state only; changing filters or views clears the selection and
 * returns to page 1. CSV export remains limited to the global view. The sentence box (M3-A6) only
 * fills the draft filters, so the user reviews and applies them like any other filter change.
 * "Add to campaign" (M4-B2 follow-up) stores selected row IDs in Assigned view so it cannot widen
 * beyond the Rep's current results; the server re-applies eligibility rules there.
 */
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";

import ActiveFilterChips from "@/components/search/ActiveFilterChips";
import ExportButton from "@/components/search/ExportButton";
import FilterPanel from "@/components/search/FilterPanel";
import NlSearchBox from "@/components/search/NlSearchBox";
import OwnershipConflictModal from "@/components/search/OwnershipConflictModal";
import ResultsTable from "@/components/search/ResultsTable";
import LeadStatusTabs, {
  headingForStatus,
  STATUS_QUERY_PARAM,
  statusFromQuery,
} from "@/components/search/LeadStatusTabs";
import SegmentPanel from "@/components/search/SegmentPanel";
import SelectionBar from "@/components/search/SelectionBar";
import styles from "@/components/search/search.module.css";
import Button, { buttonClass } from "@/components/ui/Button";
import EmptyState from "@/components/ui/EmptyState";
import ErrorState from "@/components/ui/ErrorState";
import FilterSection from "@/components/ui/FilterSection";
import PageHeader from "@/components/ui/PageHeader";
import Select from "@/components/ui/Select";
import Tabs from "@/components/ui/Tabs";
import Skeleton from "@/components/ui/Skeleton";
import {
  assignOwnerInBulkPeopleOwnerPost,
  getAssignableUsersImportsAssignableUsersGet,
  searchLeadsSearchLeadsPost,
  type AssignableUserResponse,
} from "@/lib/api-client";
import { scaledBreakpoint } from "@/lib/app-zoom";
import { listImportsImportsGet } from "@/lib/api/sdk.gen";
import type { SortDirection, SortField } from "@/lib/api/types.gen";
import { useCurrentUser } from "@/lib/auth-context";
import { saveHandoff } from "@/lib/campaigns/handoff";
import { EMPTY_FILTERS, setLeadStatus, type FilterSet, type LeadStatus } from "@/lib/search/filters";
import {
  PAGE_SIZE,
  PAGE_SIZE_OPTIONS,
  describeSearchFailure,
  nextSort,
  rowColourLegend,
} from "@/lib/search/format";
import {
  analyzeAssignConflicts,
  analyzeCampaignConflicts,
  toLeadOwnershipInfo,
  type ConflictingLead,
  type LeadOwnershipInfo,
} from "@/lib/search/ownership";
import {
  NO_SELECTION,
  selectAllMatching,
  toggleRow,
  isPageSelected,
  selectPage,
  togglePage,
  type Selection,
} from "@/lib/search/selection";
import {
  useFilterOptions,
  useSearchResults,
  type AssignedStatusFilter,
} from "@/lib/search/use-search";

const MAX_BULK_ASSIGNMENT = 500;
const MAX_CAMPAIGN_CONFLICT_SCAN = 1000;
const SEARCH_ID_PAGE_SIZE = 200;
const ASSIGNMENT_TOAST_DURATION_MS = 5000;
const ASSIGNED_STATUS_OPTIONS: readonly {
  value: AssignedStatusFilter;
  label: string;
}[] = [
  { value: "all", label: "All" },
  { value: "done", label: "Done" },
  { value: "pending", label: "Pending" },
];

type AssignmentNotice = Readonly<{ kind: "error" | "success"; text: string }>;
type AssignableUsersStatus = "loading" | "ready" | "error";

type ConflictDialogState =
  | Readonly<{
      kind: "assign";
      targetOwnerId: string;
      targetOwnerEmail: string;
      totalSelected: number;
      allIds: string[];
      unassignedIds: string[];
      conflicts: readonly ConflictingLead[];
    }>
  | Readonly<{
      kind: "campaign";
      selectionKind: "rows" | "all";
      allIds: string[] | null;
      validIds: string[];
      totalCount: number;
      conflicts: readonly ConflictingLead[];
    }>;

const wideScreenQuery = () => `(min-width: ${scaledBreakpoint(1000)}px)`;

/** True on screens wide enough for the filter panel beside the table; true where media queries are missing. */
function useIsWideScreen(): boolean {
  return useSyncExternalStore(
    (notify) => {
      if (typeof window.matchMedia !== "function") return () => {};
      const query = window.matchMedia(wideScreenQuery());
      query.addEventListener("change", notify);
      return () => query.removeEventListener("change", notify);
    },
    () => (typeof window.matchMedia === "function" ? window.matchMedia(wideScreenQuery()).matches : true),
    () => true,
  );
}

/** The filters a fresh page starts with: none, or just the status tab named in the address. */
function startingFilters(params: Pick<URLSearchParams, "get">): FilterSet {
  const status = statusFromQuery(params.get(STATUS_QUERY_PARAM));
  const base = status ? setLeadStatus(EMPTY_FILTERS, status) : EMPTY_FILTERS;
  const importId = params.get("import_id");
  if (!importId) return base;
  const outcome = params.get("outcome");
  return { ...base, import_id: importId, ...(outcome ? { import_outcome: outcome } : {}) };
}

/** Renders the whole search screen. */
export default function SearchScreen() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { id: currentUserId, email: currentUserEmail, role } = useCurrentUser();
  const currentUser = { id: currentUserId, email: currentUserEmail };
  // Only a rep creates campaigns, so only a rep sees "Add to campaign".
  const canAddToCampaign = role === "rep";
  const canAssignLeads = role === "admin";
  const [assignedView, setAssignedView] = useState(false);
  const [assignedStatus, setAssignedStatus] = useState<AssignedStatusFilter>("all");
  const showingAssigned = role === "rep" && assignedView;
  const options = useFilterOptions();
  // The tab and the import in the page address (?status=..., ?import_id=...) are part of the initial
  // state, so the first render and the first search already use them (no hydration gap).
  const [draft, setDraft] = useState<FilterSet>(() => startingFilters(searchParams));
  const [applied, setApplied] = useState<FilterSet>(() => startingFilters(searchParams));
  // True when any filter is applied; picks the hint under the empty-result message.
  const filtersActive = JSON.stringify(applied) !== JSON.stringify(EMPTY_FILTERS);
  const [sort, setSort] = useState<{ field: SortField; direction: SortDirection }>({
    field: "name",
    direction: "asc",
  });
  const [offset, setOffset] = useState(0);
  // Rows per page, chosen in the pager's "Per page" dropdown (T-260).
  const [pageSize, setPageSize] = useState(PAGE_SIZE);
  // The filter panel is shown by default on wide screens and hidden on narrow ones; the "Hide
  // filters" / "Show filters" button overrides that for the rest of the visit.
  const isWide = useIsWideScreen();
  const [sidebarChoice, setSidebarChoice] = useState<boolean | null>(null);
  const sidebarShown = sidebarChoice ?? isWide;
  const [reloadCount, setReloadCount] = useState(0);
  const [imports, setImports] = useState<ReadonlyArray<{ id: string; filename: string; created_at: string; imported?: number | null }>>([]);
  useEffect(() => {
    void listImportsImportsGet({ query: { limit: 100, offset: 0 } }).then((result) => {
      if (result.data) setImports(result.data.items);
    });
  }, []);

  function changeImport(importId: string) {
    const params = new URLSearchParams(searchParams.toString());
    if (importId) params.set("import_id", importId);
    else params.delete("import_id");
    if (importId && !params.has("outcome")) params.set("outcome", "new");
    const next = { ...EMPTY_FILTERS, ...(importId ? { import_id: importId, import_outcome: params.get("outcome") ?? "new" } : {}) };
    setApplied(next);
    setDraft(next);
    setOffset(0);
    router.replace(`/leads?${params.toString()}`);
  }
  const [selection, setSelection] = useState<Selection>(NO_SELECTION);
  // Remembers owner metadata for ticked rows across page navigation.
  const selectedLeadCache = useRef<Map<string, LeadOwnershipInfo>>(new Map());
  // Bumped when the NL box loads a draft, so the filter panel remounts and its typed revenue
  // boxes show the interpreted values.
  const [draftVersion, setDraftVersion] = useState(0);
  // The filter panel starts folded; it lives here so a remount (see the key below) keeps it open.
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [campaignError, setCampaignError] = useState<string | null>(null);
  const [assignableUsers, setAssignableUsers] = useState<AssignableUserResponse[]>([]);
  const [assignableUsersStatus, setAssignableUsersStatus] =
    useState<AssignableUsersStatus>("loading");
  const [assignmentNotice, setAssignmentNotice] = useState<AssignmentNotice | null>(null);
  const [assigning, setAssigning] = useState(false);
  const [conflictDialog, setConflictDialog] = useState<ConflictDialogState | null>(null);

  const { data, error, loading } = useSearchResults({
    scope: showingAssigned ? "assigned" : "all",
    status: assignedStatus,
    filters: applied,
    sort: sort.field,
    direction: sort.direction,
    offset,
    pageSize,
    reloadCount,
  });

  useEffect(() => {
    if (!canAssignLeads) return;
    let cancelled = false;
    void getAssignableUsersImportsAssignableUsersGet().then((result) => {
      if (cancelled) return;
      if (!result.data) {
        setAssignableUsersStatus("error");
        setAssignmentNotice({
          kind: "error",
          text: "Could not load active reps. Refresh the page and try again.",
        });
        return;
      }
      setAssignableUsers(result.data);
      setAssignableUsersStatus("ready");
    }).catch(() => {
      if (cancelled) return;
      setAssignableUsersStatus("error");
      setAssignmentNotice({
        kind: "error",
        text: "Could not load active reps. Refresh the page and try again.",
      });
    });
    return () => {
      cancelled = true;
    };
  }, [canAssignLeads]);

  useEffect(() => {
    if (assignmentNotice?.kind !== "success") return;
    const timeout = window.setTimeout(
      () => setAssignmentNotice(null),
      ASSIGNMENT_TOAST_DURATION_MS,
    );
    return () => window.clearTimeout(timeout);
  }, [assignmentNotice]);

  const rows = useMemo(() => data?.items ?? [], [data?.items]);
  const total = data?.total ?? 0;
  const hideFiltersButton = (
    <Button
      aria-expanded={sidebarShown}
      aria-controls="leads-sidebar"
      onClick={() => {
        // Hiding keeps the panel mounted (its typed text and draft stay), but an open filter menu closes.
        if (sidebarShown) setFiltersOpen(false);
        setSidebarChoice(!sidebarShown);
      }}
    >
      {sidebarShown ? "Hide filters" : "Show filters"}
    </Button>
  );
  const statusTabs = (
    <LeadStatusTabs
      className={styles.statusTabs}
      active={applied.lead_status ?? null}
      onSelect={selectStatusTab}
      activeCount={data && !loading ? total : null}
    />
  );
  const pageIds = rows.map((row) => row.person_id);
  const rowInfoById = new Map(rows.map((row) => [row.person_id, toLeadOwnershipInfo(row)]));

  useEffect(() => {
    if (selection.kind !== "rows") return;
    for (const row of rows) {
      if (selection.ids.has(row.person_id)) {
        selectedLeadCache.current.set(row.person_id, toLeadOwnershipInfo(row));
      }
    }
  }, [rows, selection]);

  /** Clears the selection and any cached row ownership snapshots. */
  function clearSelection() {
    selectedLeadCache.current.clear();
    setSelection(NO_SELECTION);
    setConflictDialog(null);
  }

  /** Hands the selection to the campaign wizard and navigates on success. */
  function commitCampaignHandoff(personIds: string[] | null, count: number) {
    const filters = selection.kind === "all" && personIds === null ? selection.filters : applied;
    if (saveHandoff({ filters, personIds, count })) {
      setConflictDialog(null);
      router.push("/campaigns/new");
    } else {
      setCampaignError("Could not pass the selection to the campaign page. Please try again.");
    }
  }

  /** Checks selected leads for ownership by another rep before proceeding to campaign creation. */
  async function addToCampaign() {
    setCampaignError(null);
    if (showingAssigned) {
      const personIds = selection.kind === "rows" ? [...selection.ids] : null;
      commitCampaignHandoff(personIds, personIds ? personIds.length : total);
      return;
    }

    if (selection.kind === "rows") {
      const ids = [...selection.ids];
      const leads = ids.map(
        (id) =>
          rowInfoById.get(id) ??
          selectedLeadCache.current.get(id) ?? { person_id: id, name: id, owner: null },
      );
      const { conflicts, validIds } = analyzeCampaignConflicts(leads, currentUser);
      if (conflicts.length > 0) {
        setConflictDialog({
          kind: "campaign",
          selectionKind: "rows",
          allIds: ids,
          validIds: [...validIds],
          totalCount: ids.length,
          conflicts,
        });
        return;
      }
      commitCampaignHandoff(ids, ids.length);
      return;
    }

    let matchingLeads: LeadOwnershipInfo[] = [];
    let resolvedAll = false;
    if (offset === 0 && rows.length >= total) {
      matchingLeads = rows.map(toLeadOwnershipInfo);
      resolvedAll = true;
    } else {
      const cap = Math.min(total, MAX_CAMPAIGN_CONFLICT_SCAN);
      const seen = new Set<string>();
      for (let pageOffset = 0; pageOffset < cap; pageOffset += SEARCH_ID_PAGE_SIZE) {
        const page = await searchLeadsSearchLeadsPost({
          body: {
            filters: selection.filters,
            sort: sort.field,
            direction: sort.direction,
            limit: SEARCH_ID_PAGE_SIZE,
            offset: pageOffset,
          },
        }).catch(() => null);
        if (!page?.data || page.data.items.length === 0) break;
        for (const item of page.data.items) {
          if (!seen.has(item.person_id)) {
            seen.add(item.person_id);
            matchingLeads.push(toLeadOwnershipInfo(item));
          }
        }
        if (page.data.items.length < SEARCH_ID_PAGE_SIZE) break;
      }
      resolvedAll = matchingLeads.length === total;
    }

    const { conflicts, validIds } = analyzeCampaignConflicts(matchingLeads, currentUser);
    if (conflicts.length > 0) {
      setConflictDialog({
        kind: "campaign",
        selectionKind: "all",
        allIds: null,
        validIds: resolvedAll ? [...validIds] : [],
        totalCount: total,
        conflicts,
      });
      return;
    }
    commitCampaignHandoff(null, total);
  }

  /** Keeps the selected tab in the page address (?status=...) so refresh and Back keep it. */
  function writeStatusToAddress(status: LeadStatus | null) {
    const url = new URL(window.location.href);
    if (status) url.searchParams.set(STATUS_QUERY_PARAM, status);
    else url.searchParams.delete(STATUS_QUERY_PARAM);
    window.history.replaceState(window.history.state, "", url);
  }

  /** Selects a tab: sets only lead_status, keeping the other filters, search and sort. */
  function selectStatusTab(status: LeadStatus | null) {
    applyFilters(setLeadStatus(applied, status));
  }

  /** Applies new filters: back to page 1 and drop the selection, which belonged to the old filters. */
  function applyFilters(next: FilterSet) {
    writeStatusToAddress(next.lead_status ?? null);
    setDraft(next);
    setApplied(next);
    setOffset(0);
    clearSelection();
    setAssignmentNotice(null);
  }

  /** Switches result scope without carrying a selection from the previous view. */
  function changeLeadView(showAssigned: boolean) {
    setAssignedView(showAssigned);
    setAssignedStatus("all");
    setOffset(0);
    clearSelection();
    setAssignmentNotice(null);
    setCampaignError(null);
  }

  /** Applies a server-side Done/Pending filter and clears rows selected under the old status. */
  function changeAssignedStatus(status: AssignedStatusFilter) {
    setAssignedStatus(status);
    setOffset(0);
    clearSelection();
  }

  /** Resolves selected leads (and their owners) within the bulk endpoint's 500-lead limit. */
  async function resolveSelectedLeads(): Promise<LeadOwnershipInfo[] | null> {
    if (selection.kind === "rows") {
      if (selection.ids.size > MAX_BULK_ASSIGNMENT) {
        setAssignmentNotice({
          kind: "error",
          text: `Bulk assignment supports up to ${MAX_BULK_ASSIGNMENT} leads at once. Select fewer leads and try again.`,
        });
        return null;
      }
      return [...selection.ids].map(
        (id) =>
          rowInfoById.get(id) ??
          selectedLeadCache.current.get(id) ?? { person_id: id, name: id, owner: null },
      );
    }

    const first = await searchLeadsSearchLeadsPost({
      body: {
        filters: selection.filters,
        sort: sort.field,
        direction: sort.direction,
        limit: SEARCH_ID_PAGE_SIZE,
        offset: 0,
      },
    }).catch(() => null);
    if (!first) {
      setAssignmentNotice({
        kind: "error",
        text: "Could not load the matching leads. Refresh the list and try again.",
      });
      return null;
    }
    if (!first.data) {
      setAssignmentNotice({
        kind: "error",
        text: `Could not load the matching leads. ${describeSearchFailure(first.response?.status)}`,
      });
      return null;
    }
    if (first.data.total > MAX_BULK_ASSIGNMENT) {
      setAssignmentNotice({
        kind: "error",
        text: `Bulk assignment supports up to ${MAX_BULK_ASSIGNMENT} leads at once. Narrow the filters and try again.`,
      });
      return null;
    }

    const leadsById = new Map<string, LeadOwnershipInfo>();
    for (const item of first.data.items) {
      leadsById.set(item.person_id, toLeadOwnershipInfo(item));
    }
    for (let pageOffset = SEARCH_ID_PAGE_SIZE; pageOffset < first.data.total; pageOffset += SEARCH_ID_PAGE_SIZE) {
      const page = await searchLeadsSearchLeadsPost({
        body: {
          filters: selection.filters,
          sort: sort.field,
          direction: sort.direction,
          limit: SEARCH_ID_PAGE_SIZE,
          offset: pageOffset,
        },
      }).catch(() => null);
      if (!page) {
        setAssignmentNotice({
          kind: "error",
          text: "Could not load the matching leads. Refresh the list and try again.",
        });
        return null;
      }
      if (!page.data) {
        setAssignmentNotice({
          kind: "error",
          text: `Could not load the matching leads. ${describeSearchFailure(page.response?.status)}`,
        });
        return null;
      }
      if (page.data.total !== first.data.total) {
        setAssignmentNotice({
          kind: "error",
          text: "The matching leads changed while loading. Clear the selection and try again.",
        });
        return null;
      }
      for (const item of page.data.items) {
        leadsById.set(item.person_id, toLeadOwnershipInfo(item));
      }
    }

    if (leadsById.size !== first.data.total) {
      setAssignmentNotice({
        kind: "error",
        text: "The matching leads changed while loading. Clear the selection and try again.",
      });
      return null;
    }
    if (leadsById.size === 0) {
      setAssignmentNotice({
        kind: "error",
        text: "No matching leads remain. Refresh the list and select leads again.",
      });
      return null;
    }
    return [...leadsById.values()];
  }

  /** Sends the bulk assignment call and refreshes the table on success. */
  async function executeBulkAssign(
    personIds: string[],
    ownerId: string,
    confirmReassign: boolean,
  ) {
    setAssignmentNotice(null);
    setAssigning(true);
    try {
      const result = await assignOwnerInBulkPeopleOwnerPost({
        body: confirmReassign
          ? { person_ids: personIds, owner_id: ownerId, confirm_reassign: true }
          : { person_ids: personIds, owner_id: ownerId },
      }).catch(() => null);
      if (!result) {
        setAssignmentNotice({
          kind: "error",
          text: "Could not assign the selected leads. Try again.",
        });
        return;
      }
      if (!result.data) {
        const status = result.response?.status;
        const text =
          status === 403
            ? "You do not have permission to assign leads."
            : status === 404
              ? "One or more selected leads no longer exist. Refresh the list and try again."
              : status === 409
                ? "One or more selected leads are already assigned to another rep. Confirm reassignment to proceed."
                : status === 422
                  ? "That rep is no longer active. Refresh the page and choose an active rep."
                  : "Could not assign the selected leads. Try again.";
        setAssignmentNotice({ kind: "error", text });
        return;
      }

      const owner = assignableUsers.find((user) => user.id === ownerId);
      const assigned = result.data.assigned;
      const leadLabel = assigned === 1 ? "lead" : "leads";
      const unchangedMessage =
        result.data.unchanged > 0
          ? ` ${result.data.unchanged} already assigned to ${owner?.email ?? "this rep"}.`
          : "";
      setAssignmentNotice({
        kind: "success",
        text: `Assigned ${assigned} ${leadLabel} to ${owner?.email ?? "the selected rep"}.${unchangedMessage}`,
      });
      clearSelection();
      setReloadCount((count) => count + 1);
    } finally {
      setAssigning(false);
      setConflictDialog(null);
    }
  }

  /** Checks for owner conflicts before assigning selected leads, prompting when needed. */
  async function assignSelectedLeads(ownerId: string) {
    setAssignmentNotice(null);
    setAssigning(true);
    let leads: LeadOwnershipInfo[] | null = null;
    try {
      leads = await resolveSelectedLeads();
    } finally {
      setAssigning(false);
    }
    if (!leads || leads.length === 0) return;

    const targetUser = assignableUsers.find((user) => user.id === ownerId);
    const targetRep = {
      id: ownerId,
      email: targetUser?.email ?? "the selected rep",
    };
    const { conflicts, unassignedIds, allIds } = analyzeAssignConflicts(leads, targetRep);
    if (conflicts.length > 0) {
      setConflictDialog({
        kind: "assign",
        targetOwnerId: ownerId,
        targetOwnerEmail: targetRep.email,
        totalSelected: leads.length,
        allIds: [...allIds],
        unassignedIds: [...unassignedIds],
        conflicts,
      });
      return;
    }

    await executeBulkAssign([...allIds], ownerId, false);
  }

  /**
   * Shows the AI-interpreted filters in the panel and applies them straight away, so the user
   * sees results without pressing "Apply filters". They can still edit the filters and re-apply.
   */
  function loadInterpretedDraft(next: FilterSet) {
    // The sentence box never changes the tab.
    applyFilters({ ...next, lead_status: applied.lead_status ?? null });
    setDraftVersion((version) => version + 1);
    setFiltersOpen(true); // show the interpreted filters so the user can review them
  }

  const clearAllFilters = () => applyFilters(setLeadStatus(EMPTY_FILTERS, applied.lead_status ?? null));

  return (
    <section className={`${styles.page} fit-page`} data-fullwidth>
      {/* Title and description (rep: All leads / Assigned switch); the tabs, sentence search and
          Export CSV sit in the row under it. */}
      <PageHeader
        title={headingForStatus(applied.lead_status ?? null)}
        titleExtra={
          role === "rep" && (
            <Tabs
              variant="pressed"
              flush
              label="Lead views"
              activeId={showingAssigned ? "assigned" : "all"}
              tabs={[
                { id: "all", label: "All leads" },
                { id: "assigned", label: "Assigned" },
              ]}
              onSelect={(id) => changeLeadView(id === "assigned")}
            />
          )
        }
      />

      {/* T-225: one control row under the header. With a result it is the SelectionBar (tabs, Hide
          filters, count on the left; Assign to, Select all, Export CSV on the right); before that
          only the tabs and the Hide filters button are shown. */}
      {data ? (
        <SelectionBar
          tabs={statusTabs}
          trailing={
            !showingAssigned && (
              <ExportButton
                filters={applied}
                sort={sort.field}
                direction={sort.direction}
                disabled={total === 0}
              />
            )
          }
          leading={hideFiltersButton}
          filtersShown={sidebarShown}
          rowLegend={rowColourLegend(rows)}
          selection={selection}
          total={total}
          onSelectAllMatching={() =>
            setSelection(
              showingAssigned ? selectPage(selection, pageIds) : selectAllMatching(applied),
            )
          }
          onClear={clearSelection}
          onAddToCampaign={() => void addToCampaign()}
          canAddToCampaign={canAddToCampaign}
          canAssignLeads={canAssignLeads}
          assignableUsers={assignableUsers}
          assignableUsersStatus={assignableUsersStatus}
          assigning={assigning}
          onAssign={(ownerId) => void assignSelectedLeads(ownerId)}
          showSelectAllMatching
          allSelected={showingAssigned ? isPageSelected(selection, pageIds) : undefined}
          selectAllTitle={
            showingAssigned
              ? `Select all ${pageIds.length} assigned leads on this page`
              : undefined
          }
        />
      ) : (
        <div className={styles.controlRow} data-filters={sidebarShown ? "shown" : "hidden"}>
          <div className={styles.controlLeft}>{hideFiltersButton}</div>
          <div className={styles.controlMain}>{statusTabs}</div>
        </div>
      )}

      <div className={styles.layout} data-sidebar={sidebarShown ? "open" : "closed"}>
        {/* T-634: always mounted, hidden with the `hidden` attribute, so nothing typed or chosen in it is lost. */}
          <aside
            id="leads-sidebar"
            className={styles.sidebar}
            aria-label="Search and filters"
            hidden={!sidebarShown}
          >
            {/* T-220: one outer card holding four panels, each with its own heading band. The scroller
                inside it keeps the card as tall as the results card (see search.module.css). */}
            <div className={styles.sidebarScroll}>
              {/* 1. Limits the list to the leads of one uploaded file (main's import filter). */}
              <FilterSection title="Uploaded file" regionLabel="Uploaded file filter">
                <div className={styles.cardBody}>
                  <Select
                    label="Uploaded file"
                    hideLabel
                    id="import-file-filter"
                    value={applied.import_id ?? ""}
                    onChange={(event) => changeImport(event.target.value)}
                  >
                    <option value="">All imports</option>
                    {imports.map((item) => (
                      <option key={item.id} value={item.id}>
                        {item.filename} ({new Date(item.created_at).toLocaleDateString()})
                        {item.imported != null ? ` — ${item.imported.toLocaleString()} new` : ""}
                      </option>
                    ))}
                  </Select>
                </div>
              </FilterSection>

              {/* 2. Sentence search (M3-A6): Enter fills the draft filters and applies them. */}
              <FilterSection title="Search by sentence" regionLabel="Search by sentence">
                <div className={styles.cardBody}>
                  <NlSearchBox onInterpreted={loadInterpretedDraft} />
                </div>
              </FilterSection>

              {/* 3. Filters: the cascading Filter by, the other filters, Apply and Clear. */}
              <FilterSection
                title="Filters"
                regionLabel="Filters"
                icon={
                  <svg
                    width="16"
                    height="16"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    aria-hidden="true"
                  >
                    <path d="M4 5h16l-6 7.5V19l-4-2v-4.5L4 5Z" />
                  </svg>
                }
              >
                {/* Remounted when an applied revenue changes, so its typed text follows a removed chip. */}
                <FilterPanel
                  key={`${applied.revenue_min ?? ""}|${applied.revenue_max ?? ""}|${draftVersion}`}
                  draft={draft}
                  options={options}
                  onChange={setDraft}
                  open={filtersOpen}
                  onToggleOpen={() => setFiltersOpen((current) => !current)}
                  onApply={applyFilters}
                  onClear={clearAllFilters}
                />
              </FilterSection>

              {/* 4. Saves the applied filters; applying a segment is the same as pressing Apply. */}
              <SegmentPanel filters={applied} onApply={applyFilters} />
            </div>
          </aside>

        <div className={styles.results}>
          <div className={styles.toolbar}>
            <ActiveFilterChips
              filters={applied}
              onChange={applyFilters}
              onClearAll={clearAllFilters}
              importName={imports.find((item) => item.id === applied.import_id)?.filename}
            />
          </div>
          {showingAssigned && (
            <div
              className={styles.assignedStatusFilters}
              role="group"
              aria-label="Filter assigned leads by status"
            >
              <span className={styles.assignedStatusLabel}>Status</span>
              <Tabs
                variant="pressed"
                flush
                label="Assigned lead status"
                activeId={assignedStatus}
                tabs={ASSIGNED_STATUS_OPTIONS.map((option) => ({ id: option.value, label: option.label }))}
                onSelect={(id) => changeAssignedStatus(id as typeof assignedStatus)}
              />
            </div>
          )}

          {error && (
            <ErrorState
              title="Could not load leads"
              message={error}
              onRetry={() => setReloadCount((count) => count + 1)}
            />
          )}
          {/* First load: a skeleton keeps the page shape; a reload keeps the old rows and shows a line. */}
          {loading &&
            (data ? (
              <p className={styles.state} aria-live="polite">
                Loading…
              </p>
            ) : (
              <div className={styles.skeletonCard}>
                <Skeleton label="Loading…" lines={8} />
              </div>
            ))}

          {/* The table and pager show once a result exists, so an empty result keeps the same
              header row and footer as a full one (T-270). */}
          {data && (
            <>
              {assignmentNotice && (
                <p
                  className={`notice ${assignmentNotice.kind === "error" ? "notice-error" : "notice-success"} ${styles.assignmentToast}`}
                  role={assignmentNotice.kind === "error" ? "alert" : "status"}
                >
                  {assignmentNotice.text}
                </p>
              )}
              {campaignError && (
                <p className={styles.notice} role="alert">
                  {campaignError}
                </p>
              )}
              <ResultsTable
                rows={rows}
                leadStatus={applied.lead_status ?? null}
                currentUser={currentUser}
                showOtherOwnerCue={!showingAssigned}
                empty={
                  loading ? null : ( // the loading skeleton or line above already covers this moment
                    filtersActive ? (
                      <EmptyState
                        title="No leads match your filters"
                        description="Try removing a filter or widening your search."
                        action={
                          <Button variant="secondary" onClick={clearAllFilters}>
                            Clear all
                          </Button>
                        }
                      />
                    ) : showingAssigned ? (
                      <EmptyState
                        title="No assigned leads yet"
                        description="Leads assigned to you will show up here."
                      />
                    ) : (
                      <EmptyState
                        title="No leads yet"
                        description="Import a lead file and the leads will show up here."
                        action={
                          <Link href="/leads/import" className={buttonClass("primary")}>
                            Import leads
                          </Link>
                        }
                      />
                    )
                  )
                }
                selection={selection}
                sort={sort.field}
                direction={sort.direction}
                onToggleRow={(id) => {
                  const info = rowInfoById.get(id);
                  if (selection.kind === "rows" && info) {
                    if (selection.ids.has(id)) selectedLeadCache.current.delete(id);
                    else selectedLeadCache.current.set(id, info);
                  }
                  setSelection((current) => toggleRow(current, id));
                }}
                onTogglePage={() => {
                  if (selection.kind === "rows") {
                    const allSelected = pageIds.length > 0 && pageIds.every((id) => selection.ids.has(id));
                    for (const id of pageIds) {
                      if (allSelected) {
                        selectedLeadCache.current.delete(id);
                      } else {
                        const info = rowInfoById.get(id);
                        if (info) selectedLeadCache.current.set(id, info);
                      }
                    }
                  }
                  setSelection((current) => togglePage(current, pageIds));
                }}
                onSort={(field) => {
                  setSort((current) => nextSort(current, field));
                  setOffset(0);
                }}
                pagination={{
                  variant: "numbered",
                  page: Math.floor(offset / pageSize) + 1,
                  pageSize,
                  total,
                  onPageChange: (page) => setOffset((page - 1) * pageSize),
                  pageSizeOptions: PAGE_SIZE_OPTIONS,
                  onPageSizeChange: (size) => {
                    setPageSize(size);
                    setOffset(0); // the old offset may not exist at the new page size
                  },
                }}
              />
            </>
          )}
        </div>
      </div>

      {conflictDialog?.kind === "assign" && (
        <OwnershipConflictModal
          open
          title="Reassign leads owned by another rep?"
          message={`${conflictDialog.conflicts.length} of ${conflictDialog.totalSelected} selected ${conflictDialog.totalSelected === 1 ? "lead is" : "leads are"} currently assigned to another rep. Assigning to ${conflictDialog.targetOwnerEmail} will overwrite existing ownership.`}
          items={conflictDialog.conflicts.map((conflict) => ({
            id: conflict.person_id,
            text: `${conflict.name} is currently assigned to ${conflict.ownerName}`,
          }))}
          primaryLabel="Reassign anyway"
          secondaryLabel={
            conflictDialog.unassignedIds.length > 0 ? "Assign only unassigned" : undefined
          }
          busy={assigning}
          onPrimary={() =>
            void executeBulkAssign(
              conflictDialog.allIds,
              conflictDialog.targetOwnerId,
              true,
            )
          }
          onSecondary={
            conflictDialog.unassignedIds.length > 0
              ? () =>
                  void executeBulkAssign(
                    conflictDialog.unassignedIds,
                    conflictDialog.targetOwnerId,
                    false,
                  )
              : undefined
          }
          onCancel={() => setConflictDialog(null)}
        />
      )}

      {conflictDialog?.kind === "campaign" && (
        <OwnershipConflictModal
          open
          title="Leads assigned to another rep"
          message="Warning: Some selected leads are already assigned to another rep. Using them may overlap with their outreach."
          items={conflictDialog.conflicts.map((conflict) => ({
            id: conflict.person_id,
            text: `${conflict.name} — Owned by ${conflict.ownerName}`,
          }))}
          primaryLabel="Use anyway"
          secondaryLabel={
            conflictDialog.validIds.length > 0 ? "Exclude other reps' leads" : undefined
          }
          onPrimary={() =>
            commitCampaignHandoff(
              conflictDialog.selectionKind === "all" ? null : conflictDialog.allIds,
              conflictDialog.totalCount,
            )
          }
          onSecondary={
            conflictDialog.validIds.length > 0
              ? () => {
                  const nextIds = conflictDialog.validIds;
                  for (const conflict of conflictDialog.conflicts) {
                    selectedLeadCache.current.delete(conflict.person_id);
                  }
                  setSelection({ kind: "rows", ids: new Set(nextIds) });
                  commitCampaignHandoff(nextIds, nextIds.length);
                }
              : undefined
          }
          onCancel={() => setConflictDialog(null)}
        />
      )}
    </section>
  );
}
