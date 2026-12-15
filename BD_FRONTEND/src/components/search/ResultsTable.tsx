"use client";

/**
 * The results table of the Leads search screen (task M3-A3, rebuilt on the shared DataTable in T-207).
 *
 * Needed so BD can scan leads, read owner and Assigned-view contact status, sort them, tick the
 * ones they want and open a lead. Each name links to /leads/{personId} by path only (the lead
 * page belongs to the other workstream, m3.md section 18). Every value is rendered as React text,
 * never as HTML. The header sticks, the checkbox and Name columns stay pinned while the table
 * scrolls sideways, and cut-off text shows its full value in a tooltip. Rows take the shared status
 * tints (amber for cooling off, green for a running campaign); the toolbar's info icon says what they mean.
 * Paging is done by the shared DataTable pager, fed by the screen. The table sits in a rounded card
 * with the pager as its footer, and an Action column holds an eye icon link to the lead page.
 */
import Link from "next/link";
import type { ReactNode } from "react";

import BadgeList from "@/components/search/BadgeList";
import Badge from "@/components/ui/Badge";
import DataTable, { type Column, type Pagination } from "@/components/ui/DataTable";
import Tooltip from "@/components/ui/Tooltip";
import TruncatedText from "@/components/ui/TruncatedText";
import { toneRowClass } from "@/lib/status";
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
  displayLocation,
  displayName,
  formatDate,
  ineligibleTooltip,
} from "@/lib/search/format";
import { NOT_STARTED_LABEL } from "@/lib/campaigns/campaigns";
import type { LeadStatus } from "@/lib/search/filters";
import { isPageSelected, isSelected, type Selection } from "@/lib/search/selection";
import { isOwnedByAnotherRep, type UserIdentity } from "@/lib/search/ownership";

type Row = SearchRow | AssignedSearchRow;

/**
 * Row tint, from the shared status tones: cooling off is warning (amber) and wins over an active
 * campaign (success, green) when both apply. A ticked row also gets the selected shade.
 */
function rowClass(row: SearchRow, selected: boolean): string | undefined {
  const classes = [
    selected ? styles.rowSelected : "",
    row.in_cooling_period
      ? toneRowClass("warning")
      : row.active_campaign_name
        ? toneRowClass("success")
        : "",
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
  if (total > 0 && sent >= total) return "Email sequence complete";
  if (row.active_campaign_sequence_finished) return "Email sequence ended early";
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
 * The "Active campaign" cell: campaign badge, cooling-period badge, both, or a dash. With the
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
      <div className={styles.campaignCell}>
        <Link
          className={`${styles.badge} ${styles.badgeCampaign}`}
          href={`/campaigns/${row.running_campaign_id}`}
          title={row.running_campaign_name}
        >
          {row.running_campaign_name}
        </Link>
      </div>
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
              : `${row.active_campaign_name} · ${sequenceProgressLabel(row)}` // full text when the chip is cut short
          }
        >
          {row.active_campaign_name} · {sequenceProgressLabel(row)}
        </Link>
      )}
      {showCooling && (
        <span
          className={`${styles.badge} ${styles.badgeCooling}`}
          title={
            row.cooling_until
              ? `Cooling until ${formatDate(row.cooling_until)}`
              : "Cooling period" // full text when the chip is cut short
          }
        >
          Cooling period{row.cooling_until ? ` · until ${formatDate(row.cooling_until)}` : ""}
        </span>
      )}
    </div>
  );
}

/**
 * Pixel widths of the columns; Email and Company are the widest so addresses and names fit.
 * T-237/T-241: the body text is bigger (`--leads-scale` in search.module.css) and every cell is one
 * line, so the widths are sized for the full values (about 13px per character at this text size).
 * Owner, Last contacted, Status and Active campaign are never cut; Name, Title, Company, Location
 * and Email end in an ellipsis (with a tooltip) past the characters noted. The table scrolls
 * sideways inside its card; the Action column holds only an icon.
 */
const WIDTHS = {
  check: "52px",
  name: "320px", // about 22 characters before an ellipsis
  title: "390px", // about 28 characters
  company: "390px", // about 28 characters
  location: "312px", // about 22 characters
  email: "550px", // about 40 characters
  owner: "440px", // the whole owner chip with a full email, never cut
  lastContacted: "190px", // "11 Dec 2026" on one line
  status: "360px", // every badge on one line
  campaign: "560px", // the campaign chip with its progress text, plus a cooling chip
  action: "84px",
} as const;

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
  pagination,
}: Readonly<{
  /** The chosen "Lead status" filter; "running_campaign" makes the Active campaign column name it. */
  leadStatus?: LeadStatus | null;
  /** Content shown instead of the rows when `rows` is empty (the "no leads" message). */
  empty?: ReactNode;
  rows: readonly Row[];
  selection: Selection;
  sort: SortField;
  direction: SortDirection;
  onToggleRow: (personId: string) => void;
  onTogglePage: () => void;
  onSort: (field: SortField) => void;
  currentUser?: UserIdentity;
  showOtherOwnerCue?: boolean;
  /** Count line, pager and page size, all drawn by the shared DataTable. */
  pagination?: Pagination;
}>) {
  const allMatching = selection.kind === "all";
  const pageIds = rows.map((row) => row.person_id);

  /** A text column that is cut with an ellipsis and shows its full value in a tooltip. */
  const textColumn = (
    key: string,
    header: string,
    width: string,
    text: (row: Row) => string,
    sortable = false,
  ): Column<Row> => ({ key, header, width, sortable, truncateText: text, cell: (row) => text(row) });

  const columns: Column<Row>[] = [
    {
      key: "select",
      header: "Select",
      width: WIDTHS.check,
      stickyLeft: true,
      headerContent: (
        <input
          type="checkbox"
          aria-label="Select all leads on this page"
          checked={isPageSelected(selection, pageIds)}
          disabled={allMatching}
          onChange={onTogglePage}
        />
      ),
      cell: (row) => (
        <input
          type="checkbox"
          aria-label={`Select ${displayName(row)}`}
          checked={isSelected(selection, row.person_id)}
          disabled={allMatching}
          onChange={() => onToggleRow(row.person_id)}
        />
      ),
    },
    {
      key: "name",
      header: "Name",
      width: WIDTHS.name,
      stickyLeft: true,
      sortable: true,
      cell: (row) => (
        <TruncatedText text={displayName(row)} href={`/leads/${row.person_id}`} className={styles.link} />
      ),
    },
    textColumn("title", "Title", WIDTHS.title, (row) => row.title ?? EMPTY_CELL, true),
    textColumn("company", "Company", WIDTHS.company, (row) => row.company?.name ?? EMPTY_CELL, true),
    textColumn("location", "Location", WIDTHS.location, (row) => displayLocation(row)),
    textColumn("email", "Email", WIDTHS.email, (row) => row.primary_email?.address ?? EMPTY_CELL),
    {
      key: "owner",
      header: "Owner",
      width: WIDTHS.owner,
      cell: (row) => {
        // The API gives the owner's name only; an unowned lead says "Unassigned".
        if (!row.owner) return <span className={styles.dim}>Unassigned</span>;
        const name = <TruncatedText text={row.owner.name} className={styles.noClip} />;
        return showOtherOwnerCue && currentUser && isOwnedByAnotherRep(row.owner, currentUser) ? (
          <span className={styles.ownerOtherBadge} title="Assigned to another rep">
            {name}
          </span>
        ) : (
          name
        );
      },
    },
    {
      key: "last_contacted_at",
      header: "Last contacted",
      width: WIDTHS.lastContacted,
      sortable: true,
      cell: (row) => <span className={row.last_contacted_at ? undefined : styles.dim}>{formatDate(row.last_contacted_at)}</span>,
    },
    {
      key: "status",
      header: "Status",
      width: WIDTHS.status,
      cell: (row) => (
        <div className={styles.statusCell} title={ineligibleTooltip(row) || undefined}>
          {"done" in row && <Badge tone={row.done ? "success" : "warning"}>{row.done ? "Done" : "Pending"}</Badge>}
          <BadgeList
            badges={row.badges}
            flags={row.flags}
            coolingUntil={row.cooling_until ? formatDate(row.cooling_until) : undefined}
          />
          {/* Reasons with no badge of their own, so every Not eligible lead says why. */}
          {(row.ineligible_reasons ?? [])
            .filter((reason) => REASONS_WITHOUT_BADGE.includes(reason))
            .map((reason) => (
              <Badge tone="warning" key={reason}>
                {REASON_LABELS[reason]}
              </Badge>
            ))}
        </div>
      ),
    },
    {
      key: "campaign",
      header: "Active campaign",
      width: WIDTHS.campaign,
      cell: (row) => <ActiveCampaignCell row={row} showRunning={leadStatus === "running_campaign"} />,
    },
    {
      // Eye icon: opens the same lead page as the Name link (no row menu).
      key: "action",
      header: "Action",
      width: WIDTHS.action,
      cell: (row) => (
        <Tooltip text="View lead">
          <Link
            href={`/leads/${row.person_id}`}
            className={styles.actionIcon}
            aria-label={`View lead ${displayName(row)}`}
          >
            <svg
              width="18"
              height="18"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.8"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12Z" />
              <circle cx="12" cy="12" r="3" />
            </svg>
          </Link>
        </Tooltip>
      ),
    },
  ];

  return (
    <div className={styles.tableCard}>
      <DataTable
        caption="Leads matching the filters"
        columns={columns}
        rows={rows}
        rowId={(row) => row.person_id}
        rowClassName={(row) => rowClass(row, isSelected(selection, row.person_id))}
        sort={{ key: sort, direction }}
        onSortChange={(key) => onSort(key as SortField)}
        noun={["lead", "leads"]}
        hideCount
        fill
        pagination={pagination}
        empty={empty}
      />
    </div>
  );
}
