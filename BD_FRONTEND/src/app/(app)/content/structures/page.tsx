/**
 * Structures route (task M4-A5).
 *
 * Needed so the menu link "Structures" opens the three email layouts. The page only renders the
 * client component; every rule and permission is enforced by the server.
 */
import SettingsTabs from "@/components/content/SettingsTabs";
import StructuresScreen from "@/components/content/StructuresScreen";

/** Renders the Settings sub-tabs and the structures screen. */
export default function StructuresPage() {
  return (
    <>
      <SettingsTabs active="structures" />
      <StructuresScreen />
    </>
  );
}
