/**
 * The one rule for showing the "Add contact" buttons of a campaign (T-203).
 *
 * Needed so the header button (beside "Review the drafts") and the Contacts tab button always
 * agree. It only decides what is shown; the server (POST /campaigns/{id}/leads) enforces the real
 * rule again and answers 409 when adding is not possible.
 */
import type { CampaignStatus } from "@/lib/campaigns/api";

/** Statuses in which adding is allowed: before submit and until the campaign is fully approved. */
const ADD_CONTACT_STATUSES: readonly CampaignStatus[] = [
  "draft",
  "awaiting_review",
  "waiting_for_approval",
  "approved",
];

/**
 * True for the owning rep of a campaign in draft, awaiting_review, waiting_for_approval or
 * approved whose leads are not all approved yet. Generating, running, paused,
 * pending_admin_approval, completed and cancelled hide it, which also covers scheduled or launched
 * sending (the campaign is running then; the response carries no separate scheduled flag).
 *
 * @param campaign The campaign's status and owner id.
 * @param user The signed-in user's id and role.
 * @param approvalsDone True when every active lead is approved (nothing left to decide).
 */
export function canAddContacts(
  campaign: Readonly<{ status: CampaignStatus; owner: Readonly<{ id: string }> }>,
  user: Readonly<{ id: string; role: string }>,
  approvalsDone: boolean,
): boolean {
  return (
    user.role === "rep" &&
    campaign.owner.id === user.id &&
    ADD_CONTACT_STATUSES.includes(campaign.status) &&
    !approvalsDone
  );
}
