/**
 * Company page route (task M3-B5; the shell came from M3-0).
 *
 * Needed so the lead page can link to /companies/{companyId}. The page only reads the id from
 * the address and renders the client component; every rule and permission is enforced by the
 * server.
 */
import CompanyPage from "@/components/lead/CompanyPage";

/** Renders the company page for the id in the address (route params are a promise in Next.js 16). */
export default async function CompanyRoute({ params }: { params: Promise<{ companyId: string }> }) {
  const { companyId } = await params;
  return <CompanyPage companyId={companyId} />;
}
