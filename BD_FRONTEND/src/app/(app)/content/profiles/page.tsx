/**
 * Profiles route (task M4-A5).
 *
 * Needed so the size and industry guidance has a page; it is reached from the Voice page, so it
 * has no menu entry of its own. The page only renders the client component; every rule and
 * permission is enforced by the server.
 */
import ProfilesScreen from "@/components/content/ProfilesScreen";

/** Renders the profiles screen. */
export default function ProfilesPage() {
  return <ProfilesScreen />;
}
