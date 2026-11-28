/**
 * Empty shell for the campaign creation wizard (M4-0, workstream W2).
 *
 * Needed so the route exists now; the wizard arrives in M4-B2.
 */
import PlaceholderPage from "@/components/PlaceholderPage";

/** Renders the placeholder for the New campaign wizard. */
export default function NewCampaignPage() {
  return (
    <PlaceholderPage title="New campaign" availability="The campaign wizard arrives in M4." />
  );
}
