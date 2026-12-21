"use client";

/**
 * The slim toolbar row above the results (tasks M3-A3, T-212): the lead count and selection on the
 * left, the actions on the right.
 *
 * Needed so BD sees how many leads match and how many are chosen, can widen the choice to every
 * lead matching the filters (the filter is kept, not a list of leads, so the count is never stale)
 * and can start a campaign from the selection ("Add to campaign", which only calls the handler the
 * screen passes). admins can also assign the selected leads to an active rep. A
 * disabled action explains itself in a tooltip that opens on hover and on keyboard focus, and an
 * info icon beside the count explains the green and amber rows. Assigned view uses page-scoped
 * selection so a campaign handoff cannot widen beyond the rep's explicitly selected rows. It holds
 * no rule: every handler and count comes from the screen.
 * T-225/T-226: this is the ONE control row of the Leads page and it uses the same two columns as
 * the content below it: above the filter column the Hide filters button (`leading`) and the count;
 * above the table the status tabs (`tabs`) from the table's left edge, and the actions plus the
 * Export CSV button (`trailing`) at its right edge. With the filters hidden the tabs follow the
 * button directly. Below 1000px the parts simply wrap in that order.
 */
import { useRef, useState, type ReactNode } from "react";

import type { AssignableUserResponse } from "@/lib/api-client";
import styles from "@/components/search/search.module.css";
import Button from "@/components/ui/Button";
import Tooltip from "@/components/ui/Tooltip";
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
  allSelected,
  leading,
  rowLegend,
  tabs,
  trailing,
  filtersShown = true,
}: Readonly<{
  selection: Selection;
  total: number;
  onSelectAllMatching: () => void;
  onClear: () => void;
  onAddToCampaign: () => void;
  /** Only a rep creates campaigns, so everyone else does not see the button. */
  canAddToCampaign: boolean;
  /** Assignment is available to admins; the backend remains authoritative. */
  canAssignLeads: boolean;
  assignableUsers: readonly AssignableUserResponse[];
  assignableUsersStatus: "loading" | "ready" | "error";
  assigning: boolean;
  onAssign: (ownerId: string) => void;
  /** Shows the selection button when the current view supports it. */
  showSelectAllMatching?: boolean;
  /** Optional tooltip override for views where the button selects only the current page. */
  selectAllTitle?: string;
  /** True when Select all has nothing left to add; defaults to "every matching lead is selected". */
  allSelected?: boolean;
  /** Control placed first in the row (the Hide/Show filters button). */
  leading?: ReactNode;
  /** Explanation of the row colours, or null when no row is tinted. */
  rowLegend?: string | null;
  /** The status tabs, placed first in the row. */
  tabs?: ReactNode;
  /** Control placed last on the right (Export CSV). */
  trailing?: ReactNode;
  /** Whether the filter column is shown; the row's two columns follow it. */
  filtersShown?: boolean;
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
  // "Clear selection" appears beside it once anything is ticked, so a ticked page can still be
  // widened to every match or dropped, without clearing first (T-203).
  const hasSelection = count > 0;
  const nothingLeftToSelect = allSelected ?? selection.kind === "all";
  const canSelectAll = showSelectAllMatching && total > 0 && !nothingLeftToSelect;
  // T-260: the label says how many leads it will select, across every page.
  const selectAllLabel =
    total > 0 ? `Select all ${total.toLocaleString("en-US")} leads` : "Select all";
  const selectAllButtonTitle =
    selectAllTitle ?? `Select all ${total} leads matching the current filters`;
  // The count is one line that never wraps (so the row never changes height); the full text is its tooltip.
  const selectionTitle = hasSelection
    ? `${total.toLocaleString("en-US")} ${total === 1 ? "lead" : "leads"} · ${count.toLocaleString("en-US")} selected${selection.kind === "all" ? " (every lead matching the filters)" : ""}`
    : undefined;
  const campaignReason = count === 0 ? "Tick one or more leads to add them to a campaign" : undefined;
  const assignReason = count === 0 ? "Tick one or more leads to assign them to a rep" : assignTitle;

  /**
   * A button that is disabled for a reason is wrapped in a focusable host so the reason opens on
   * hover and on keyboard focus (a disabled button itself can never take focus).
   */
  function withReason(button: ReactNode, reason: string | undefined) {
    // The wrapper stays when there is no reason, so the button is not remounted (and does not lose
    // focus) the moment it becomes enabled; it is only a tab stop while it carries a reason.
    return (
      <Tooltip text={reason ?? ""} align="end" placement="below">
        <span className={styles.reasonHost} tabIndex={reason ? 0 : undefined}>
          {button}
        </span>
      </Tooltip>
    );
  }

  return (
    <div className={styles.controlRow} data-filters={filtersShown ? "shown" : "hidden"}>
      <div className={styles.controlLeft}>
        {leading}
        <span className={styles.selectionText} role="status" aria-live="polite" title={selectionTitle}>
          {total.toLocaleString("en-US")} {total === 1 ? "lead" : "leads"}
          {hasSelection && (
            <>
              {" · "}
              {count.toLocaleString("en-US")} selected
              {selection.kind === "all" ? " (every lead matching the filters)" : ""}
            </>
          )}
        </span>
        {rowLegend && (
          <Tooltip text={rowLegend} placement="below">
            <button type="button" className={styles.infoButton} aria-label="What do the row colours mean?">
              <span aria-hidden="true">i</span>
            </button>
          </Tooltip>
        )}
      </div>
      <div className={styles.controlMain}>
        {tabs}
      <div className={styles.listBarActions}>
        {canAddToCampaign &&
          withReason(
            <Button variant="primary" disabled={count === 0} onClick={onAddToCampaign}>
              Add to campaign
            </Button>,
            campaignReason,
          )}
        {canAssignLeads && (
          <div className={styles.assignmentControl}>
            {withReason(
              <Button
                ref={assignButtonRef}
                variant="secondary"
                disabled={assignDisabled}
                aria-expanded={assignMenuOpen}
                aria-controls="assign-leads-rep-options"
                onKeyDown={(event) => {
                  if (event.key === "Escape") setAssignMenuOpen(false);
                }}
                onClick={() => setAssignMenuOpen((open) => !open)}
              >
                Assign to
              </Button>,
              assignDisabled ? assignReason : undefined,
            )}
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
        {showSelectAllMatching && hasSelection && (
          <Button variant="secondary" title="Clear the current selection" onClick={onClear}>
            Clear selection
          </Button>
        )}
        {showSelectAllMatching && (
          <Button
            variant="secondary"
            disabled={!canSelectAll}
            title={
              canSelectAll
                ? selectAllButtonTitle
                : nothingLeftToSelect && total > 0
                  ? "Every lead is already selected"
                  : "There are no leads to select"
            }
            onClick={onSelectAllMatching}
          >
            {selectAllLabel}
          </Button>
        )}
        </div>
        <div className={styles.listBarExport}>{trailing}</div>
      </div>
    </div>
  );
}
