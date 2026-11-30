/**
 * Campaigns route (task M4-B2; the shell came from M4-0).
 *
 * Needed so the menu link "Campaigns" opens the campaign list. The page only renders the client
 * component; every rule and permission is enforced by the server.
 */
import CampaignList from "@/components/campaigns/CampaignList";

/** Renders the campaign list. */
export default function CampaignsPage() {
  return <CampaignList />;
}
