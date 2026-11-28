/**
 * Empty shell for the sequence review screen (M4-0, workstream W2).
 *
 * Needed so the route exists now; the three-email sequence view, validation results and review
 * actions arrive in M4-B5.
 */
import PlaceholderPage from "@/components/PlaceholderPage";

/** Renders the placeholder for one sequence's review page. */
export default function SequenceReviewPage() {
  return (
    <PlaceholderPage title="Sequence review" availability="The sequence review arrives in M4." />
  );
}
