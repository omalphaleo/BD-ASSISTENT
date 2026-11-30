/**
 * Campaign detail route (task M4-B2; the shell came from M4-0).
 *
 * Needed so a campaign in the list can be opened at /campaigns/{campaignId}. The page only reads
 * the id from the address and renders the client component; every rule and permission is
 * enforced by the server.
 */
import CampaignDetail from "@/components/campaigns/CampaignDetail";

/** Renders the campaign for the id in the address (route params are a promise in Next.js 16). */
export default async function CampaignRoute({
  params,
}: {
  params: Promise<{ campaignId: string }>;
}) {
  const { campaignId } = await params;
  return <CampaignDetail campaignId={campaignId} />;
}
