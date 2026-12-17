/**
 * Sorting, paging, row actions and status icons of the Campaigns list (T-536).
 *
 * Needed so the redesigned list keeps its sort options, the Review/Edit action of each row, the
 * items of the "..." menu and the icon of each status badge in one tested place instead of inside
 * the component. Presentation only: every link goes to a page that already exists, and the server
 * still decides who may see or change a campaign.
 */
import type { CampaignResponse } from "@/lib/campaigns/api";
import { MONITOR_STATUSES } from "@/lib/campaigns/campaigns";
import type { ReviewIconKind } from "@/components/review/ReviewIcons";

/** Campaigns per page of the list (the list had no paging before T-536). */
export const CAMPAIGN_LIST_PAGE_SIZE = 18;

/** The "Sort by" choices; each one works on fields the list response already has. */
export type CampaignSort = "recent" | "oldest" | "name" | "leads" | "target";

export const CAMPAIGN_SORTS: ReadonlyArray<Readonly<{ id: CampaignSort; label: string }>> = [
  { id: "recent", label: "Recent" },
  { id: "oldest", label: "Oldest" },
  { id: "name", label: "Name (A to Z)" },
  { id: "leads", label: "Most leads" },
  { id: "target", label: "Target date (soonest)" },
];

/** Rows in the chosen order (a copy; the input is not changed). Equal rows keep a stable name order. */
export function sortCampaigns(
  rows: readonly CampaignResponse[],
  sort: CampaignSort,
): CampaignResponse[] {
  const byName = (a: CampaignResponse, b: CampaignResponse) => a.name.localeCompare(b.name);
  const created = (row: CampaignResponse) => Date.parse(row.created_at);
  const copy = [...rows];
  switch (sort) {
    case "oldest":
      return copy.sort((a, b) => created(a) - created(b) || byName(a, b));
    case "name":
      return copy.sort(byName);
    case "leads":
      return copy.sort((a, b) => b.lead_count - a.lead_count || byName(a, b));
    case "target":
      // A campaign with no target date goes last.
      return copy.sort((a, b) => {
        const left = a.target_completion_date ? Date.parse(a.target_completion_date) : Infinity;
        const right = b.target_completion_date ? Date.parse(b.target_completion_date) : Infinity;
        return left === right ? byName(a, b) : left < right ? -1 : 1;
      });
    default:
      return copy.sort((a, b) => created(b) - created(a) || byName(a, b));
  }
}

/** One page of rows (page 1 is the first); a page past the end is clamped to the last one. */
export function pageOfCampaigns<Row>(rows: readonly Row[], page: number, pageSize: number): Row[] {
  const pageCount = Math.max(1, Math.ceil(rows.length / pageSize));
  const current = Math.min(Math.max(page, 1), pageCount);
  return rows.slice((current - 1) * pageSize, current * pageSize);
}

/** The small button of a row: Edit for the owner's draft, View for someone else's draft, Review after. */
export type RowAction = Readonly<{ label: "Edit" | "View" | "Review"; href: string }>;

/** The row's main action; every target is a page that exists today. */
export function rowActionFor(campaign: CampaignResponse, isOwner: boolean): RowAction {
  if (campaign.status === "draft") {
    return { label: isOwner ? "Edit" : "View", href: `/campaigns/${campaign.id}` };
  }
  return { label: "Review", href: `/review?campaign=${campaign.id}` };
}

/** One entry of the "..." menu. */
export type RowMenuItem = Readonly<{ label: string; href: string }>;

/**
 * The "..." menu of a row: only links to pages the campaign detail page already offers. There is
 * no delete, cancel, pause or other state change here; those stay on the campaign page where the
 * server checks the person's permission.
 */
export function rowMenuItems(campaign: CampaignResponse): RowMenuItem[] {
  const items: RowMenuItem[] = [{ label: "Open campaign", href: `/campaigns/${campaign.id}` }];
  if (campaign.status !== "draft") {
    items.push({ label: "Review emails", href: `/review?campaign=${campaign.id}` });
  }
  if (MONITOR_STATUSES.includes(campaign.status)) {
    items.push({
      label: "Open execution monitor",
      href: `/campaigns/${campaign.id}/monitor`,
    });
  }
  return items;
}

/** The icon drawn inside a status badge. */
export function campaignStatusIcon(status: string): ReviewIconKind {
  switch (status) {
    case "draft":
      return "draft";
    case "generating":
      return "generating";
    case "awaiting_review":
      return "eye";
    case "waiting_for_approval":
    case "pending_admin_approval":
      return "waiting_for_approval";
    case "approved":
      return "approved";
    case "running":
      return "play";
    case "paused":
      return "pause";
    case "completed":
      return "pass";
    case "cancelled":
      return "rejected";
    default:
      return "all";
  }
}
