/**
 * Data and wording for adding contacts to a draft campaign (T-467).
 *
 * Needed so the "Add contacts" dialog holds no rule: this file asks the existing lead search for
 * candidates, reads which leads the campaign already has, words each lead's status and the server's
 * skipped reasons in plain English, and builds the confirmation text. Who may add, which leads
 * qualify and which campaign states allow it are decided by the server (POST /campaigns/{id}/leads).
 */
import {
  listCampaignLeadsCampaignsCampaignIdLeadsGet,
  searchLeadsSearchLeadsPost,
  type CampaignLeadsAddResponse,
  type SearchRow,
} from "@/lib/campaigns/api";
import { reasonLabel } from "@/lib/campaigns/campaigns";

/** Candidates shown per request in the dialog. */
export const ADD_DIALOG_PAGE_SIZE = 25;
/** Most leads the campaign contacts endpoint returns per request. */
const MEMBER_PAGE_SIZE = 200;

/** Plain-English wording of the reasons the add route can skip a lead for (besides eligibility ones). */
const EXTRA_SKIP_LABELS: Record<string, string> = {
  already_in_campaign: "Already in this campaign",
  not_found: "Lead not found",
};

/** The wording of a skipped reason: the extra ones above, an eligibility reason, or the code as given. */
export function skipReasonLabel(reason: string): string {
  return EXTRA_SKIP_LABELS[reason] ?? reasonLabel(reason);
}

/** The confirmation text after an add: "N contacts added", plus "M skipped (reasons)" when any. */
export function addedMessage(result: CampaignLeadsAddResponse): string {
  const added = result.added.length;
  const parts = [`${added} ${added === 1 ? "contact" : "contacts"} added`];
  if (result.skipped.length > 0) {
    const counts = new Map<string, number>();
    for (const item of result.skipped) {
      const label = skipReasonLabel(item.reason);
      counts.set(label, (counts.get(label) ?? 0) + 1);
    }
    const reasons = Array.from(counts, ([label, n]) => `${label} (${n})`).join(", ");
    parts.push(`${result.skipped.length} skipped: ${reasons}`);
  }
  return parts.join(". ");
}

/** A candidate's state in this dialog: selectable, or blocked with the reason to show. */
export type CandidateState = Readonly<{ blocked: boolean; note: string }>;

/** Already in the campaign, or ineligible by what the search returned, or free to tick. */
export function candidateState(row: SearchRow, memberIds: ReadonlySet<string>): CandidateState {
  if (memberIds.has(row.person_id)) return { blocked: true, note: skipReasonLabel("already_in_campaign") };
  const reasons = row.ineligible_reasons ?? [];
  if (reasons.length > 0) return { blocked: true, note: reasons.map(reasonLabel).join(", ") };
  return { blocked: false, note: "Eligible" };
}

/** Every person id already in the campaign, read page by page from the campaign's leads endpoint. */
export async function loadMemberIds(campaignId: string): Promise<Set<string>> {
  const ids = new Set<string>();
  for (let offset = 0; ; offset += MEMBER_PAGE_SIZE) {
    const result = await listCampaignLeadsCampaignsCampaignIdLeadsGet({
      path: { campaign_id: campaignId },
      query: { limit: MEMBER_PAGE_SIZE, offset },
    });
    if (!result.data) throw new Error("members");
    for (const lead of result.data.items) ids.add(lead.person_id);
    if (offset + MEMBER_PAGE_SIZE >= result.data.total) return ids;
  }
}

/** One page of leads for the typed text, and the total behind it. */
export type CandidatePage = Readonly<{ rows: SearchRow[]; total: number }>;

/**
 * Leads for the dialog from the existing lead search. The search has no name or email filter: the
 * text is matched against the job title and against the company name (two searches, merged
 * without repeats). Opted-out leads are included so their reason is visible.
 */
export async function searchCandidates(text: string, offset: number): Promise<CandidatePage> {
  const term = text.trim();
  const base = { show_opted_out: true };
  const filterSets = term
    ? [
        { ...base, titles: [term] },
        { ...base, company_names: [term] },
      ]
    : [base];
  const pages = await Promise.all(
    filterSets.map((filters) =>
      searchLeadsSearchLeadsPost({
        body: { filters, sort: "name", direction: "asc", limit: ADD_DIALOG_PAGE_SIZE, offset },
      }),
    ),
  );
  const rows = new Map<string, SearchRow>();
  let total = 0;
  for (const page of pages) {
    if (!page.data) throw new Error("search");
    total = Math.max(total, page.data.total);
    for (const row of page.data.items) rows.set(row.person_id, row);
  }
  return { rows: Array.from(rows.values()), total };
}
