/**
 * Empty shell for the size and industry Profiles screen (M4-0, workstream W1).
 *
 * Needed so the route agreed in M4-0 exists now; the profile editors arrive in M4-A5 and are
 * reached from the Voice page, so this route has no menu entry of its own.
 */
import PlaceholderPage from "@/components/PlaceholderPage";

/** Renders the placeholder for Profiles. */
export default function ProfilesPage() {
  return (
    <PlaceholderPage title="Profiles" availability="The profile screens arrive in M4." />
  );
}
