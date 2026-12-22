"use client";

/**
 * The Company Profile & Voice page body (T-205).
 *
 * Needed so one page holds everything about how Alphaleo presents itself: Company Details (moved
 * here from the Email structures page), the voice (Company Messaging and Writing Preferences,
 * with History and Defaults) and the Segment Profiles. It only arranges the existing screens under
 * the shared PageHeader; each keeps its own data, saving, AI Assist and permission rules.
 */
import CompanyDetailsCard from "@/components/content/CompanyDetailsCard";
import ProfilesScreen from "@/components/content/ProfilesScreen";
import VoiceScreen from "@/components/content/VoiceScreen";
import PageHeader from "@/components/ui/PageHeader";
import { useCurrentUser } from "@/lib/auth-context";

/** Renders the header and the three parts. */
export default function CompanyProfileVoicePage() {
  const isAdmin = useCurrentUser().role === "admin";
  return (
    <div className="settings-page">
      <PageHeader
        title="Company Profile & Voice"
        description="Manage company information, AI writing preferences, and segment-specific messaging guidelines."
      />
      <CompanyDetailsCard isAdmin={isAdmin} />
      <VoiceScreen />
      <ProfilesScreen />
    </div>
  );
}
