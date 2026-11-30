/**
 * The Review route (task M4-B5; the shell came from M3-B3 and M4-0).
 *
 * Needed so reps reach their drafted sequences at /review, optionally for one campaign with
 * /review?campaign={id}. The page only reads the optional campaign id from the address and
 * renders the client component; every rule and permission is enforced by the server.
 */
import ReviewQueue from "@/components/review/ReviewQueue";

/** Renders the review queue (route search params are a promise in Next.js 16). */
export default async function ReviewPage({
  searchParams,
}: {
  searchParams: Promise<{ campaign?: string }>;
}) {
  const { campaign } = await searchParams;
  return <ReviewQueue campaignId={campaign} />;
}
