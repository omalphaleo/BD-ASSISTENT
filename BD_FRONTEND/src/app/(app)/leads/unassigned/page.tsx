/**
 * Unassigned leads route (task M3-B3; the shell came from M3-0).
 *
 * Needed so the menu link "Unassigned" opens the list of leads without an owner. The page only
 * renders the client component; every rule and permission is enforced by the server.
 */
import UnassignedScreen from "@/components/lead/UnassignedScreen";

/** Renders the Unassigned leads screen. */
export default function UnassignedLeadsPage() {
  return <UnassignedScreen />;
}
