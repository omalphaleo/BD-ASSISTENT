/**
 * Voice & Profiles route: the company voice and the segment profiles on one page (T-181).
 *
 * Needed so the first Settings tab holds everything that shapes the AI's wording: the voice card
 * on top and the size and industry profiles below it. The page only renders client components;
 * every rule and permission is enforced by the server.
 */
import ProfilesScreen from "@/components/content/ProfilesScreen";
import SettingsTabs from "@/components/content/SettingsTabs";
import VoiceScreen from "@/components/content/VoiceScreen";

/** Renders the Settings sub-tabs, the voice screen and the segment profiles. */
export default function VoicePage() {
  return (
    <>
      <SettingsTabs active="voice" />
      <VoiceScreen />
      <ProfilesScreen />
    </>
  );
}
