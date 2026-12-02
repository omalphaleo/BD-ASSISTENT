"use client";

/**
 * The bar above the results showing what is selected (task M3-A3).
 *
 * Needed so BD sees how many leads are chosen, can widen the choice to every lead matching the
 * filters (the filter is kept, not a list of leads, so the count is never stale) and can start a
 * campaign from the selection ("Add to campaign", enabled by M4-B2; it only calls the handler the
 * screen passes, which hands the selection to the campaign wizard). Holds no rule.
 */
import styles from "@/components/search/search.module.css";
import { selectedCount, type Selection } from "@/lib/search/selection";

/** Renders the count, Clear selection, the campaign button and, at the far right, Select all. */
export default function SelectionBar({
  selection,
  total,
  onSelectAllMatching,
  onClear,
  onAddToCampaign,
  canAddToCampaign,
}: Readonly<{
  selection: Selection;
  total: number;
  onSelectAllMatching: () => void;
  onClear: () => void;
  onAddToCampaign: () => void;
  /** Only a rep creates campaigns, so everyone else does not see the button. */
  canAddToCampaign: boolean;
}>) {
  const count = selectedCount(selection, total);
  // "Select all" is always offered (T-194): it selects every lead matching the applied filters,
  // on every page, not only the rows shown. Nothing to select when there are no matches.
  const canSelectAll = selection.kind === "rows" && total > 0;
  return (
    <div
      className={`${styles.selectionBar} ${count > 0 ? styles.selectionBarActive : ""}`}
      role="status"
    >
      <span className={styles.selectionText}>
        {count} selected
        {selection.kind === "all" ? " (every lead matching the filters)" : ""}
      </span>
      {count > 0 && (
        <button className={styles.secondary} type="button" onClick={onClear}>
          Clear selection
        </button>
      )}
      {canAddToCampaign && (
        <button
          className={styles.primary}
          style={{ flex: "none" }}
          type="button"
          disabled={count === 0}
          title={count === 0 ? "Select at least one lead first" : undefined}
          onClick={onAddToCampaign}
        >
          Add to campaign
        </button>
      )}
      <button
        className={styles.secondary}
        type="button"
        disabled={!canSelectAll}
        title={`Select all ${total} leads matching the current filters`}
        onClick={onSelectAllMatching}
      >
        Select all
      </button>
    </div>
  );
}
