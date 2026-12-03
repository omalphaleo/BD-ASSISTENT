"use client";

/**
 * The Leads search screen (task M3-A3, milestone/m3.md section 19).
 *
 * Needed so BD can find leads by industry, size, place, title, technology, revenue, funding,
 * Salesforce use and status flags, and pick some or all of them (D-024, D-025, D-106). It joins
 * the filter panel, chips, results table, pager and selection bar. Reps can switch to a backend-
 * scoped Assigned view with Done/Pending contact-history filters. It decides nothing: the server
 * builds the query, hides opted-out leads by default and attaches the badges. Managers and admins
 * can assign selected leads to an active rep through the existing bulk endpoint. Filters, order,
 * page and selection live in page state only; changing filters or views clears the selection and
 * returns to page 1. CSV export remains limited to the global view. The sentence box (M3-A6) only
 * fills the draft filters, so the user reviews and applies them like any other filter change.
 * "Add to campaign" (M4-B2 follow-up) stores selected row IDs in Assigned view so it cannot widen
 * beyond the Rep's current results; the server re-applies eligibility rules there.
 */
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import ActiveFilterChips from "@/components/search/ActiveFilterChips";
import ExportButton from "@/components/search/ExportButton";
import FilterPanel from "@/components/search/FilterPanel";
import NlSearchBox from "@/components/search/NlSearchBox";
import Pagination from "@/components/search/Pagination";
import ResultsTable from "@/components/search/ResultsTable";
import SegmentPanel from "@/components/search/SegmentPanel";
import SelectionBar from "@/components/search/SelectionBar";
import styles from "@/components/search/search.module.css";
import {
  assignOwnerInBulkPeopleOwnerPost,
  getAssignableUsersImportsAssignableUsersGet,
  searchLeadsSearchLeadsPost,
  type AssignableUserResponse,
} from "@/lib/api-client";
import type { SortDirection, SortField } from "@/lib/api/types.gen";
import { useCurrentUser } from "@/lib/auth-context";
import { saveHandoff } from "@/lib/campaigns/handoff";
import { EMPTY_FILTERS, type FilterSet } from "@/lib/search/filters";
import { describeSearchFailure, nextSort } from "@/lib/search/format";
import {
  NO_SELECTION,
  selectAllMatching,
  toggleRow,
  togglePage,
  type Selection,
} from "@/lib/search/selection";
import {
  useFilterOptions,
  useSearchResults,
  type AssignedStatusFilter,
} from "@/lib/search/use-search";

const MAX_BULK_ASSIGNMENT = 500;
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

/** Renders the whole search screen. */
export default function SearchScreen() {
  const router = useRouter();
  const { role } = useCurrentUser();
  // Only a rep creates campaigns, so only a rep sees "Add to campaign".
  const canAddToCampaign = role === "rep";
  const canAssignLeads = role === "admin" || role === "manager";
  const [assignedView, setAssignedView] = useState(false);
  const [assignedStatus, setAssignedStatus] = useState<AssignedStatusFilter>("all");
  const showingAssigned = role === "rep" && assignedView;
  const options = useFilterOptions();
  const [draft, setDraft] = useState<FilterSet>(EMPTY_FILTERS);
  const [applied, setApplied] = useState<FilterSet>(EMPTY_FILTERS);
  // True when any filter is applied; picks the hint under the empty-result message.
  const filtersActive = JSON.stringify(applied) !== JSON.stringify(EMPTY_FILTERS);
  const [sort, setSort] = useState<{ field: SortField; direction: SortDirection }>({
    field: "name",
    direction: "asc",
  });
  const [offset, setOffset] = useState(0);
  const [reloadCount, setReloadCount] = useState(0);
  const [selection, setSelection] = useState<Selection>(NO_SELECTION);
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

  const { data, error, loading } = useSearchResults({
    scope: showingAssigned ? "assigned" : "all",
    status: assignedStatus,
    filters: applied,
    sort: sort.field,
    direction: sort.direction,
    offset,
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

  const rows = data?.items ?? [];
  const total = data?.total ?? 0;
  const pageIds = rows.map((row) => row.person_id);

  /** Hands the selection to the campaign wizard: the filters, and the ticked ids for rows. */
  function addToCampaign() {
    const handoff =
      selection.kind === "all"
        ? { filters: selection.filters, personIds: null, count: total }
        : { filters: applied, personIds: [...selection.ids], count: selection.ids.size };
    if (saveHandoff(handoff)) router.push("/campaigns/new");
    else setCampaignError("Could not pass the selection to the campaign page. Please try again.");
  }

  /** Applies new filters: back to page 1 and drop the selection, which belonged to the old filters. */
  function applyFilters(next: FilterSet) {
    setDraft(next);
    setApplied(next);
    setOffset(0);
    setSelection(NO_SELECTION);
    setAssignmentNotice(null);
  }

  /** Switches result scope without carrying a selection from the previous view. */
  function changeLeadView(showAssigned: boolean) {
    setAssignedView(showAssigned);
    setAssignedStatus("all");
    setOffset(0);
    setSelection(NO_SELECTION);
    setAssignmentNotice(null);
    setCampaignError(null);
  }

  /** Applies a server-side Done/Pending filter and clears rows selected under the old status. */
  function changeAssignedStatus(status: AssignedStatusFilter) {
    setAssignedStatus(status);
    setOffset(0);
    setSelection(NO_SELECTION);
  }

  /** Resolves "select all matching" to IDs within the existing bulk endpoint's 500-lead limit. */
  async function resolveSelectedPersonIds(): Promise<string[] | null> {
    if (selection.kind === "rows") {
      if (selection.ids.size > MAX_BULK_ASSIGNMENT) {
        setAssignmentNotice({
          kind: "error",
          text: `Bulk assignment supports up to ${MAX_BULK_ASSIGNMENT} leads at once. Select fewer leads and try again.`,
        });
        return null;
      }
      return [...selection.ids];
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

    const ids = first.data.items.map((row) => row.person_id);
    for (let offset = SEARCH_ID_PAGE_SIZE; offset < first.data.total; offset += SEARCH_ID_PAGE_SIZE) {
      const page = await searchLeadsSearchLeadsPost({
        body: {
          filters: selection.filters,
          sort: sort.field,
          direction: sort.direction,
          limit: SEARCH_ID_PAGE_SIZE,
          offset,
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
      ids.push(...page.data.items.map((row) => row.person_id));
    }

    const uniqueIds = [...new Set(ids)];
    if (uniqueIds.length !== first.data.total) {
      setAssignmentNotice({
        kind: "error",
        text: "The matching leads changed while loading. Clear the selection and try again.",
      });
      return null;
    }
    if (uniqueIds.length === 0) {
      setAssignmentNotice({
        kind: "error",
        text: "No matching leads remain. Refresh the list and select leads again.",
      });
      return null;
    }
    return uniqueIds;
  }

  /** Assigns the selected rows, then clears the selection and reloads the table. */
  async function assignSelectedLeads(ownerId: string) {
    setAssignmentNotice(null);
    setAssigning(true);
    try {
      const personIds = await resolveSelectedPersonIds();
      if (!personIds || personIds.length === 0) return;

      const result = await assignOwnerInBulkPeopleOwnerPost({
        body: { person_ids: personIds, owner_id: ownerId },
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
      setSelection(NO_SELECTION);
      setReloadCount((count) => count + 1);
    } finally {
      setAssigning(false);
    }
  }

  /**
   * Shows the AI-interpreted filters in the panel and applies them straight away, so the user
   * sees results without pressing "Apply filters". They can still edit the filters and re-apply.
   */
  function loadInterpretedDraft(next: FilterSet) {
    applyFilters(next);
    setDraftVersion((version) => version + 1);
    setFiltersOpen(true); // show the interpreted filters so the user can review them
  }

  return (
    <section className={`${styles.page} fit-page`} data-fullwidth>
      <header className={styles.header}>
        <div>
          <div className={styles.titleRow}>
            <h1 className={styles.title}>Leads</h1>
            {role === "rep" && (
              <div className={styles.leadViews} role="group" aria-label="Lead views">
                <button
                  className={`${styles.viewButton} ${showingAssigned ? "" : styles.viewButtonActive}`}
                  type="button"
                  aria-pressed={!showingAssigned}
                  onClick={() => changeLeadView(false)}
                >
                  All leads
                </button>
                <button
                  className={`${styles.viewButton} ${showingAssigned ? styles.viewButtonActive : ""}`}
                  type="button"
                  aria-pressed={showingAssigned}
                  onClick={() => changeLeadView(true)}
                >
                  Assigned
                </button>
              </div>
            )}
          </div>
          <p className={styles.subtitle}>
            Find leads, then tick the ones you want. Opted-out leads are hidden unless you ask for
            them.
          </p>
        </div>
        {data && (
          <div className={styles.headerActions}>
            <span className={styles.total}>
              {total} {showingAssigned ? "assigned leads" : "leads"} match
            </span>
            {!showingAssigned && (
              <ExportButton
                filters={applied}
                sort={sort.field}
                direction={sort.direction}
                disabled={total === 0}
              />
            )}
          </div>
        )}
      </header>

      <div className={styles.layout}>
        <aside className={styles.sidebar}>
          {/* Sentence search (M3-A6): fills the draft filters below; the user still presses Apply. */}
          <NlSearchBox onInterpreted={loadInterpretedDraft} />

      {/* Remounted when an applied revenue changes, so its typed text follows a removed chip. */}
          <FilterPanel
            key={`${applied.revenue_min ?? ""}|${applied.revenue_max ?? ""}|${draftVersion}`}
            draft={draft}
            options={options}
            onChange={setDraft}
            open={filtersOpen}
            onToggleOpen={() => setFiltersOpen((current) => !current)}
            onApply={applyFilters}
            onClear={() => applyFilters(EMPTY_FILTERS)}
          />

          {/* Last box of the sidebar for every role (T-259). Saves the applied filters; applying a
              segment is the same as pressing Apply (page 1, no selection). */}
          <SegmentPanel filters={applied} onApply={applyFilters} />
        </aside>

        <div className={styles.results}>
          <ActiveFilterChips filters={applied} onChange={applyFilters} />
          {showingAssigned && (
            <div
              className={styles.assignedStatusFilters}
              role="group"
              aria-label="Filter assigned leads by status"
            >
              <span className={styles.assignedStatusLabel}>Status</span>
              {ASSIGNED_STATUS_OPTIONS.map((option) => (
                <button
                  key={option.value}
                  className={`${assignedStatus === option.value ? styles.primary : styles.secondary} ${styles.assignedFilterButton}`}
                  type="button"
                  aria-pressed={assignedStatus === option.value}
                  onClick={() => changeAssignedStatus(option.value)}
                >
                  {option.label}
                </button>
              ))}
            </div>
          )}

          {error && (
            <p className={styles.notice} role="alert">
              {error}
              <button
                className={styles.secondary}
                type="button"
                onClick={() => setReloadCount((count) => count + 1)}
              >
                Retry
              </button>
            </p>
          )}
          {loading && (
            <p className={styles.state} aria-live="polite">
              Loading…
            </p>
          )}

          {/* Toolbar, table and pager are always shown once a result exists, so an empty result
              has the same card, header row and footer as a full one (T-270). */}
          {data && (
            <>
              <SelectionBar
                selection={selection}
                total={total}
                onSelectAllMatching={() => setSelection(selectAllMatching(applied))}
                onClear={() => setSelection(NO_SELECTION)}
                onAddToCampaign={addToCampaign}
                canAddToCampaign={canAddToCampaign}
                canAssignLeads={canAssignLeads}
                assignableUsers={assignableUsers}
                assignableUsersStatus={assignableUsersStatus}
                assigning={assigning}
                onAssign={assignSelectedLeads}
                showSelectAllMatching={!showingAssigned}
              />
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
                empty={
                  loading ? null : ( // the "Loading…" line above already covers this moment
                    <div className={styles.emptyBody}>
                      <p className={styles.emptyTitle}>
                        {showingAssigned
                          ? "No assigned leads match these filters."
                          : "No leads match these filters."}
                      </p>
                      <p className={styles.emptyHint}>
                        {filtersActive
                          ? "Try removing a filter or widening your search."
                          : "There are no leads yet. Import a lead file and they will show up here."}
                      </p>
                    </div>
                  )
                }
                selection={selection}
                sort={sort.field}
                direction={sort.direction}
                onToggleRow={(id) => setSelection((current) => toggleRow(current, id))}
                onTogglePage={() => setSelection((current) => togglePage(current, pageIds))}
                onSort={(field) => {
                  setSort((current) => nextSort(current, field));
                  setOffset(0);
                }}
              />
              <Pagination offset={offset} total={total} onOffsetChange={setOffset} />
            </>
          )}
        </div>
      </div>
    </section>
  );
}
