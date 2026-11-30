/**
 * Profiles route (kept for old links): sends visitors to the combined Voice & Profiles tab.
 *
 * Needed because the segment profiles now live on /content/voice together with the company voice
 * (T-181), so a bookmark of /content/profiles still lands on the right screen.
 */
import { redirect } from "next/navigation";

/** Redirects to the Voice & Profiles tab. */
export default function ProfilesPage() {
  redirect("/content/voice");
}
