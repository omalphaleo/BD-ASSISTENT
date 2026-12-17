/**
 * Campaign rows, status cards, sorting and paging of the Review list (T-535).
 *
 * Needed so the Review page, which lists one expandable row per campaign, keeps its grouping,
 * counts and ordering in one tested place instead of inside the components. The rows are built
 * from the sequences the review queue endpoint already returns plus the campaign list (status
 * and creation date); everything here is display logic only, the server still decides who sees
 * which campaign and what each status means.
 */
import type { SequenceStatus, SequenceSummary } from "@/lib/review/api";
import { groupByCampaign } from "@/lib/review/review";
import type { StatusTone } from "@/lib/status";

/** Campaigns per page of the Review list (the queue itself still loads up to QUEUE_LIMIT rows). */
export const REVIEW_PAGE_SIZE = 10;

/** The campaign facts the queue endpoint does not carry (from the campaign list endpoint). */
export type CampaignInfo = Readonly<{
  id: string;
  status: string;
  createdAt: string;
}>;

/** One row of the list. */
export type CampaignRowData = Readonly<{
  campaignId: string;
  campaignName: string;
  /** All sequences of the campaign in the loaded queue, whatever the status filter says. */
  totalSequences: number;
  /** The campaign's own status, or null when the campaign list could not be read. */
  status: string | null;
  createdAt: string | null;
  /** Newest change among the campaign's sequences (ISO text), used by the "Recent" sort. */
  latestUpdate: string;
  /** Sequences that match the search and the status card, in review order (ready first). */
  sequences: SequenceSummary[];
  /** How many of them wait for the signed-in person. */
  actionCount: number;
}>;

/** One status card: "all" or a sequence status the page has always filtered by. */
export type StatusCardId = "all" | SequenceStatus;

/** The cards, left to right. Generating stays visible in the rows but has no card (T-535). */
export const STATUS_CARDS: ReadonlyArray<
  Readonly<{ id: StatusCardId; label: string; tone: StatusTone }>
> = [
  { id: "all", label: "All campaigns", tone: "neutral" },
  { id: "needs_attention", label: "Needs attention", tone: "danger" },
  { id: "ready", label: "Ready", tone: "info" },
  { id: "waiting_for_approval", label: "Waiting for approval", tone: "warning" },
  { id: "approved", label: "Approved", tone: "success" },
  { id: "rejected", label: "Cancelled", tone: "neutral" },
];

/** The sort choices; every one works on the loaded rows, so no request is needed. */
export type ReviewSort = "recent" | "action" | "name" | "size";

export const SORT_OPTIONS: ReadonlyArray<Readonly<{ id: ReviewSort; label: string }>> = [
  { id: "recent", label: "Recent" },
  { id: "action", label: "Needs my action first" },
  { id: "name", label: "Name (A to Z)" },
  { id: "size", label: "Most sequences" },
];

/** The saved sort value, or "recent" when it is missing or unknown. */
export function parseSort(value: string | undefined): ReviewSort {
  return SORT_OPTIONS.some((option) => option.id === value) ? (value as ReviewSort) : "recent";
}

/**
 * Builds the rows: one per campaign that has a sequence in `visible`.
 *
 * `all` is the whole loaded queue (counts of "N sequences" must not shrink when a status card is
 * chosen); `info` adds the campaign status and creation date where the campaign list had them.
 */
export function buildCampaignRows(
  visible: readonly SequenceSummary[],
  all: readonly SequenceSummary[],
  info: ReadonlyMap<string, CampaignInfo>,
  actionStatuses: readonly SequenceStatus[],
): CampaignRowData[] {
  const totals = new Map<string, number>();
  for (const item of all) totals.set(item.campaign_id, (totals.get(item.campaign_id) ?? 0) + 1);
  return groupByCampaign(visible, actionStatuses).map((group): CampaignRowData => {
    // groups are in review order (ready, needs attention, waiting, generating, approved, cancelled)
    const sequences = group.groups.flatMap((entry) => entry.items);
    const known = info.get(group.campaignId);
    return {
      campaignId: group.campaignId,
      campaignName: group.campaignName,
      totalSequences: totals.get(group.campaignId) ?? group.total,
      status: known?.status ?? null,
      createdAt: known?.createdAt ?? null,
      latestUpdate: sequences.reduce(
        (latest, item) => (Date.parse(item.updated_at) > Date.parse(latest) ? item.updated_at : latest),
        sequences[0].updated_at,
      ),
      sequences,
      actionCount: group.actionCount,
    };
  });
}

/** Rows in the chosen order; "action" keeps the order groupByCampaign gives (waiting for me first). */
export function sortCampaignRows(rows: readonly CampaignRowData[], sort: ReviewSort): CampaignRowData[] {
  const copy = [...rows];
  switch (sort) {
    case "recent":
      return copy.sort(
        (a, b) =>
          Date.parse(b.latestUpdate) - Date.parse(a.latestUpdate) ||
          a.campaignName.localeCompare(b.campaignName),
      );
    case "name":
      return copy.sort((a, b) => a.campaignName.localeCompare(b.campaignName));
    case "size":
      return copy.sort(
        (a, b) => b.totalSequences - a.totalSequences || a.campaignName.localeCompare(b.campaignName),
      );
    default:
      return copy;
  }
}

/** One page of rows (page 1 is the first); a page past the end is clamped to the last one. */
export function pageOfRows<Row>(rows: readonly Row[], page: number, pageSize: number): Row[] {
  const pageCount = Math.max(1, Math.ceil(rows.length / pageSize));
  const current = Math.min(Math.max(page, 1), pageCount);
  return rows.slice((current - 1) * pageSize, current * pageSize);
}

/** "3 sequences" or "1 sequence". */
export function sequenceCountLabel(count: number): string {
  return `${count.toLocaleString("en-US")} sequence${count === 1 ? "" : "s"}`;
}

/** The meta line under the campaign name: "N sequences" plus the creation date when it is known. */
export function rowMetaLine(
  row: Pick<CampaignRowData, "totalSequences" | "createdAt">,
  formatDate: (value: string) => string,
): string {
  const count = sequenceCountLabel(row.totalSequences);
  return row.createdAt ? `${count}, Created on ${formatDate(row.createdAt)}` : count;
}
