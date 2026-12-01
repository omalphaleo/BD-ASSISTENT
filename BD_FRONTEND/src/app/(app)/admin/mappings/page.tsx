/**
 * Mappings admin route (tasks M2-B6, T-192).
 *
 * Needed so the single menu link "Mappings" opens both the Source profile and the Manual mapping
 * tools. The page only renders the client component; every rule and permission is enforced by
 * the server.
 */
import MappingsHub from "@/components/admin/MappingsHub";

/** Renders the Mappings page with its two tabs. */
export default function MappingsPage() {
  return <MappingsHub />;
}
