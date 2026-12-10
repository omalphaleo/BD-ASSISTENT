"use client";

/**
 * The results table of the Leads search screen (task M3-A3).
 *
 * Needed so BD can scan leads, read owner and Assigned-view contact status, sort them, tick the
 * ones they want and open a lead. Each name links to /leads/{personId} by path only (the lead
 * page belongs to the other workstream, m3.md section 18). Every value is rendered as React text,
 * never as HTML. The table scrolls sideways inside its card on narrow screens.
 */
import Link from "next/link";
import { useEffect, useRef, type ReactNode } from "react";

import BadgeList from "@/components/search/BadgeList";
import styles from "@/components/search/search.module.css";
import type {
  AssignedSearchRow,
  SearchRow,
  SortDirection,
  SortField,
} from "@/lib/api/types.gen";
import {
  EMPTY_CELL,
  REASONS_WITHOUT_BADGE,
  REASON_LABELS,
  SORTABLE_COLUMNS,
  displayLocation,
  displayName,
  formatDate,
  ineligibleTooltip,
} from "@/lib/search/format";
import { NOT_STARTED_LABEL } from "@/lib/campaigns/campaigns";
import type { LeadStatus } from "@/lib/search/filters";
import { isPageSelected, isSelected, type Selection } from "@/lib/search/selection";
import { isOwnedByAnotherRep, type UserIdentity } from "@/lib/search/ownership";

/** Columns in the header: checkbox, name, title, company, location, email, owner, last contacted, status. */
const COLUMN_COUNT = 10;

/** Row highlight: cooling period (amber) wins over an active campaign (teal) when both apply. */
function rowClass(row: SearchRow, selected: boolean): string | undefined {
  const classes = [
    selected ? styles.rowSelected : "",
    row.in_cooling_period ? styles.rowCooling : row.active_campaign_name ? styles.rowActiveCampaign : "",
  ].filter(Boolean);
  return classes.length > 0 ? classes.join(" ") : undefined;
}

/**
 * What the campaign chip says about the lead's progress in the sequence (T-248): not started,
 * first email sent, follow-up k of N sent, complete, or ended early (every step sent or cancelled
 * with fewer than all sent). N is the number of follow-ups: the total steps minus the first email.
 */
function sequenceProgressLabel(row: SearchRow): string {
  const sent = row.active_campaign_steps_sent ?? 0;
  const total = row.active_campaign_steps_total ?? 0;
  if (total > 0 && sent >= total) return "Sequence complete";
  if (row.active_campaign_sequence_finished) return "Sequence ended early";
  if (sent === 0) return NOT_STARTED_LABEL;
  if (sent === 1) return "First email sent";
  return `Follow-up ${sent - 1} of ${total - 1} sent`;
}

/** True once nothing more will be sent in the lead's active campaign (complete or ended early). */
function sequenceIsOver(row: SearchRow): boolean {
  const sent = row.active_campaign_steps_sent ?? 0;
  const total = row.active_campaign_steps_total ?? 0;
  return (total > 0 && sent >= total) || row.active_campaign_sequence_finished === true;
}

/**
 * The "Active Campaign" cell: campaign badge, cooling-period badge, both, or a dash. With the
 * "Running campaign" status chosen it names the Running campaign instead (a link); a lead whose
 * Running campaign the viewer may not see shows no name (T-238).
 */
function ActiveCampaignCell({
  row,
  showRunning,
}: Readonly<{ row: SearchRow; showRunning: boolean }>) {
  if (showRunning) {
    if (!row.running_campaign_name || !row.running_campaign_id) {
      return <span className={styles.dim}>-</span>;
    }
    return (
      <Link
        className={`${styles.badge} ${styles.badgeCampaign}`}
        href={`/campaigns/${row.running_campaign_id}`}
      >
        {row.running_campaign_name}
      </Link>
    );
  }
  if (!row.active_campaign_name && !row.in_cooling_period) {
    return <span className={styles.dim}>-</span>;
  }
  // While the sequence is still running the cooling chip stays hidden (T-248). A lead with no
  // active campaign keeps it, because there is no sequence to wait for.
  const showCooling =
    row.in_cooling_period && (!row.active_campaign_name || sequenceIsOver(row));
  return (
    <div className={styles.campaignCell}>
      {row.active_campaign_name && row.active_campaign_id && (
        <Link
          className={`${styles.badge} ${styles.badgeCampaign}`}
          href={`/campaigns/${row.active_campaign_id}`}
          title={
            row.active_campaign_target_date
              ? `Campaign ends ${row.active_campaign_target_date}`
              : undefined
          }
        >
          {row.active_campaign_name} · {sequenceProgressLabel(row)}
        </Link>
      )}
      {showCooling && (
        <span
          className={`${styles.badge} ${styles.badgeCooling}`}
          title={row.cooling_until ? `Cooling until ${formatDate(row.cooling_until)}` : undefined}
        >
          Cooling period{row.cooling_until ? ` · until ${formatDate(row.cooling_until)}` : ""}
        </span>
      )}
    </div>
  );
}

const COLUMN_LABEL =new Map(SORTABLE_COLUMNS.map((column) => [column.field, column.label]));

/** Renders the header and one row per lead, including Done/Pending in the Assigned view. */
export default function ResultsTable({
  rows,
  selection,
  sort,
  direction,
  onToggleRow,
  onTogglePage,
  onSort,
  empty,
  currentUser,
  showOtherOwnerCue = false,
  leadStatus = null,
}: Readonly<{
  /** The chosen "Lead status" filter; "running_campaign" makes the Active Campaign column name it. */
  leadStatus?: LeadStatus | null;
  /** Content of the single row shown when `rows` is empty (the "no leads" message). */
  empty?: ReactNode;
  rows: readonly (SearchRow | AssignedSearchRow)[];
  selection: Selection;
  sort: SortField;
  direction: SortDirection;
  onToggleRow: (personId: string) => void;
  onTogglePage: () => void;
  onSort: (field: SortField) => void;
  currentUser?: UserIdentity;
  showOtherOwnerCue?: boolean;
}>) {
  // The table scrolls inside its own window (T-207); a new page, filter or sort starts at the top.
  const scrollRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const box = scrollRef.current;
    if (box) {
      box.scrollTop = 0;
      box.scrollLeft = 0;
    }
  }, [rows]);
  const allMatching = selection.kind === "all";
  const pageIds = rows.map((row) => row.person_id);

  function sortableHeader(field: SortField) {
    const active = sort === field;
    const label = COLUMN_LABEL.get(field) ?? field;
    return (
      <th
        scope="col"
        aria-sort={active ? (direction === "asc" ? "ascending" : "descending") : "none"}
      >
        <button
          type="button"
          className={`${styles.sortButton} ${active ? styles.sortActive : ""}`}
          onClick={() => onSort(field)}
        >
          {label}
          {active ? (
            direction === "asc" ? " ▲" : " ▼"
          ) : (
            <span className={styles.sortIdle} aria-hidden="true">
              {" "}
              ↕
            </span>
          )}
        </button>
      </th>
    );
  }

  return (
    <div className={styles.tableWrap} ref={scrollRef}>
      <table className={styles.table}>
        <caption className="visually-hidden">Leads matching the filters</caption>
        <thead>
          <tr>
            <th scope="col" className={styles.checkCell}>
              <input
                type="checkbox"
                aria-label="Select all leads on this page"
                checked={isPageSelected(selection, pageIds)}
                disabled={allMatching}
                onChange={onTogglePage}
              />
            </th>
            {sortableHeader("name")}
            {sortableHeader("title")}
            {sortableHeader("company")}
            <th scope="col">Location</th>
            <th scope="col">Email</th>
            <th scope="col">Owner</th>
            {sortableHeader("last_contacted_at")}
            <th scope="col">Status</th>
            <th scope="col">Active Campaign</th>
          </tr>
        </thead>
        <tbody>
          {/* No rows: keep the header above and show the message in one full-width cell, so the
              card looks the same as when it has leads (T-270). */}
          {rows.length === 0 && (
            <tr className={styles.emptyRow}>
              <td colSpan={COLUMN_COUNT}>{empty}</td>
            </tr>
          )}
          {rows.map((row) => {
            const name = displayName(row);
            return (
              <tr key={row.person_id} className={rowClass(row, isSelected(selection, row.person_id))}>
                <td className={styles.checkCell}>
                  <input
                    type="checkbox"
                    aria-label={`Select ${name}`}
                    checked={isSelected(selection, row.person_id)}
                    disabled={allMatching}
                    onChange={() => onToggleRow(row.person_id)}
                  />
                </td>
                <td>
                  <Link className={styles.link} href={`/leads/${row.person_id}`}>
                    {name}
                  </Link>
                </td>
                <td className={styles.clip} title={row.title ?? undefined}>
                  {row.title ?? EMPTY_CELL}
                </td>
                <td className={styles.clip} title={row.company?.name ?? undefined}>
                  {row.company?.name ?? EMPTY_CELL}
                </td>
                <td className={styles.clip} title={displayLocation(row)}>
                  {displayLocation(row)}
                </td>
                <td className={styles.clipEmail} title={row.primary_email?.address ?? undefined}>
                  {row.primary_email?.address ?? EMPTY_CELL}
                </td>
                <td className={row.owner ? undefined : styles.dim}>
                  {row.owner ? (
                    showOtherOwnerCue && currentUser && isOwnedByAnotherRep(row.owner, currentUser) ? (
                      <span
                        className={styles.ownerOtherBadge}
                        title="Assigned to another rep"
                      >
                        {row.owner.name}
                      </span>
                    ) : (
                      row.owner.name
                    )
                  ) : (
                    "Unassigned"
                  )}
                </td>
                <td className={row.last_contacted_at ? undefined : styles.dim}>
                  {formatDate(row.last_contacted_at)}
                </td>
                <td title={ineligibleTooltip(row) || undefined}>
                  <span>{row.owner ? `Assigned to ${row.owner.name}` : "Unassigned"}</span>
                  {"done" in row && (
                    <span className={row.done ? "badge badge-ok" : "badge badge-warn"}>
                      {row.done ? "Done" : "Pending"}
                    </span>
                  )}
                  <BadgeList badges={row.badges} flags={row.flags} />
                  {/* Reasons with no badge of their own, so every Not eligible lead says why. */}
                  {(row.ineligible_reasons ?? [])
                    .filter((reason) => REASONS_WITHOUT_BADGE.includes(reason))
                    .map((reason) => (
                      <span className={`${styles.badge} ${styles.badgeWarn}`} key={reason}>
                        {REASON_LABELS[reason]}
                      </span>
                    ))}
                </td>
                <td>
                  <ActiveCampaignCell row={row} showRunning={leadStatus === "running_campaign"} />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
