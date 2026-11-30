/**
 * Sequence review route (task M4-B5; the shell came from M4-0).
 *
 * Needed so one lead's three-email sequence opens at /review/{sequenceId}. The page only reads
 * the id from the address and renders the client component; every rule and permission is
 * enforced by the server.
 */
import SequenceReview from "@/components/review/SequenceReview";

/** Renders the sequence for the id in the address (route params are a promise in Next.js 16). */
export default async function SequenceReviewPage({
  params,
}: {
  params: Promise<{ sequenceId: string }>;
}) {
  const { sequenceId } = await params;
  return <SequenceReview sequenceId={sequenceId} />;
}
