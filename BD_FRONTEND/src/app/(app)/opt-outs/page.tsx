/**
 * Opt-outs route (task M3-B1; the shell came from M3-0).
 *
 * Needed so the menu link "Opt-outs" opens the opt-out list. The page only renders the client
 * component; every rule and permission is enforced by the server.
 */
import OptOutsScreen from "@/components/optouts/OptOutsScreen";

/** Renders the Opt-outs screen. */
export default function OptOutsPage() {
  return <OptOutsScreen />;
}
