/**
 * New campaign route (task M4-B2; the shell came from M4-0).
 *
 * Needed so the "New campaign" link opens the creation wizard. The page only renders the client
 * component; every rule and permission is enforced by the server.
 */
import CampaignWizard from "@/components/campaigns/CampaignWizard";

/** Renders the campaign creation wizard. */
export default function NewCampaignPage() {
  return <CampaignWizard />;
}
