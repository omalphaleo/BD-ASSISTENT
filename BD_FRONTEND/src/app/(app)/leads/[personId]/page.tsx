/**
 * Lead page route (tasks M3-B5 and M3-B6; the shell came from M3-0).
 *
 * Needed so a search result or a company page can link to /leads/{personId}. The page only reads
 * the id from the address and renders the client component; every rule and permission is
 * enforced by the server.
 */
import LeadPage from "@/components/lead/LeadPage";

/** Renders the lead page for the id in the address (route params are a promise in Next.js 16). */
export default async function LeadRoute({ params }: { params: Promise<{ personId: string }> }) {
  const { personId } = await params;
  return <LeadPage personId={personId} />;
}
