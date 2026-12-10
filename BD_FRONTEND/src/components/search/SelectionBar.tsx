"use client";

/**
 * The bar above the results showing what is selected (task M3-A3).
 *
 * Needed so BD sees how many leads are chosen, can widen the choice to every lead matching the
 * filters (the filter is kept, not a list of leads, so the count is never stale) and can start a
 * campaign from the selection ("Add to campaign", enabled by M4-B2; it only calls the handler the
 * screen passes, which hands the selection to the campaign wizard). Managers and admins can also
 * assign the selected leads to an active rep. Assigned view uses page-scoped selection so a
 * campaign handoff cannot widen beyond the rep's explicitly selected rows.
 */
import { useRef, useState } from "react";

import type { AssignableUserResponse } from "@/lib/api-client";
import styles from "@/components/search/search.module.css";
import Button from "@/components/ui/Button";
import { selectedCount, type Selection } from "@/lib/search/selection";

/** Renders selection actions, including the Assign to dropdown before Select all. */
export default function SelectionBar({
  selection,
  total,
  onSelectAllMatching,
  onClear,
  onAddToCampaign,
  canAddToCampaign,
  canAssignLeads,
  assignableUsers,
  assignableUsersStatus,
  assigning,
  onAssign,
  showSelectAllMatching = true,
  selectAllTitle,
}: Readonly<{
  selection: Selection;
  total: number;
  onSelectAllMatching: () => void;
  onClear: () => void;
  onAddToCampaign: () => void;
  /** Only a rep creates campaigns, so everyone else does not see the button. */
  canAddToCampaign: boolean;
  /** Assignment is available to managers and admins; the backend remains authoritative. */
  canAssignLeads: boolean;
  assignableUsers: readonly AssignableUserResponse[];
  assignableUsersStatus: "loading" | "ready" | "error";
  assigning: boolean;
  onAssign: (ownerId: string) => void;
  /** Shows the selection button when the current view supports it. */
  showSelectAllMatching?: boolean;
  /** Optional tooltip override for views where the button selects only the current page. */
  selectAllTitle?: string;
}>) {
  const [assignMenuOpen, setAssignMenuOpen] = useState(false);
  const assignButtonRef = useRef<HTMLButtonElement>(null);
  const count = selectedCount(selection, total);
  const assignDisabled =
    count === 0 || assigning || assignableUsersStatus !== "ready" || assignableUsers.length === 0;
  const assignTitle =
    count === 0
      ? "Select at least one lead first"
      : assigning
        ? "Assignment is in progress"
        : assignableUsersStatus === "loading"
          ? "Loading active reps"
          : assignableUsersStatus === "error"
            ? "Could not load active reps; refresh the page to try again"
            : assignableUsers.length === 0
              ? "No active reps are available"
              : undefined;
  // "Select all" is always offered (T-194): it selects every lead matching the applied filters,
  // on every page, not only the rows shown. Nothing to select when there are no matches.
  const hasSelection = count > 0;
  const canSelectAll = showSelectAllMatching && (hasSelection || total > 0);
  // T-260: the label says how many leads it will select, across every page.
  const selectionButtonLabel = hasSelection
    ? "Clear selection"
    : total > 0
      ? `Select all ${total.toLocaleString("en-US")} leads`
      : "Select all";
  const selectionButtonTitle =
    hasSelection
      ? "Clear the current selection"
      : selectAllTitle ?? `Select all ${total} leads matching the current filters`;
  return (
    <div
      className={`${styles.selectionBar} ${count > 0 ? styles.selectionBarActive : ""}`}
      role="status"
    >
      <span className={styles.selectionText}>
        {count} selected
        {selection.kind === "all" ? " (every lead matching the filters)" : ""}
      </span>
      {canAddToCampaign && (
        <Button
          variant="primary"
          disabled={count === 0}
          disabledReason="Select leads to add to a campaign"
          onClick={onAddToCampaign}
        >
          Add to campaign
        </Button>
      )}
      {canAssignLeads && (
        <div className={styles.assignmentControl}>
          <Button
            ref={assignButtonRef}
            variant="secondary"
            disabled={assignDisabled}
            disabledReason={assignTitle}
            aria-expanded={assignMenuOpen}
            aria-controls="assign-leads-rep-options"
            onKeyDown={(event) => {
              if (event.key === "Escape") setAssignMenuOpen(false);
            }}
            onClick={() => setAssignMenuOpen((open) => !open)}
          >
            Assign to
          </Button>
          {assignMenuOpen && (
            <div
              className={styles.assignmentMenu}
              id="assign-leads-rep-options"
              role="group"
              aria-label="Choose a rep"
            >
              {assignableUsers.map((user) => (
                <button
                  className={styles.assignmentMenuItem}
                  key={user.id}
                  type="button"
                  disabled={assigning}
                  onKeyDown={(event) => {
                    if (event.key === "Escape") {
                      setAssignMenuOpen(false);
                      assignButtonRef.current?.focus();
                    }
                  }}
                  onClick={() => {
                    setAssignMenuOpen(false);
                    assignButtonRef.current?.focus();
                    onAssign(user.id);
                  }}
                >
                  {user.email}
                </button>
              ))}
            </div>
          )}
        </div>
      )}
      {canAssignLeads && assignableUsersStatus === "ready" && assignableUsers.length === 0 && (
        <span className={styles.assignmentEmpty}>No active reps available</span>
      )}
      {showSelectAllMatching && (
        <Button
          variant="secondary"
          disabled={!canSelectAll}
          disabledReason="There are no leads to select"
          title={selectionButtonTitle}
          onClick={hasSelection ? onClear : onSelectAllMatching}
        >
          {selectionButtonLabel}
        </Button>
      )}
    </div>
  );
}
