/**
 * Voice route (task M4-A5).
 *
 * Needed so the menu link "Voice and profiles" opens the global writing voice. The page only
 * renders the client component; every rule and permission is enforced by the server.
 */
import VoiceScreen from "@/components/content/VoiceScreen";

/** Renders the voice screen. */
export default function VoicePage() {
  return <VoiceScreen />;
}
