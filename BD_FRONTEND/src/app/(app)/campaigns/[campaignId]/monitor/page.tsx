/**
 * Campaign execution monitor route: /campaigns/{campaignId}/monitor.
 *
 * Needed so a running or paused campaign can be watched and controlled on its own live page. The
 * page only reads the id from the address and renders the client component; every rule and
 * permission is enforced by the server.
 */
import MonitorScreen from "@/components/monitor/MonitorScreen";

/** Renders the monitor for the id in the address (route params are a promise in Next.js 16). */
export default async function MonitorRoute({
  params,
}: {
  params: Promise<{ campaignId: string }>;
}) {
  const { campaignId } = await params;
  return <MonitorScreen campaignId={campaignId} />;
}
