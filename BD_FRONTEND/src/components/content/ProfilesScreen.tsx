"use client";

/**
 * The Profiles screen: size and industry writing guidance (task M4-A5, D-085, D-113).
 *
 * Needed so every BD user can read the guidance that shapes each lead's email (a lead's size
 * profile and industry profile are combined), and so an admin can edit each one, restore its
 * built-in default and read its history. The size ranges and profile names are fixed. The
 * role only chooses the layout; the server enforces who may save or restore.
 * T-228: each group (Company size, Industry) is a card in a two-column grid with an icon tile, its
 * title and a collapse chevron (the shared Accordion); its profiles are rows inside it.
 */

import ProfileCard from "@/components/content/ProfileCard";
import NavIcon from "@/components/NavIcons";
import Accordion from "@/components/ui/Accordion";
import { useCurrentUser } from "@/lib/auth-context";
import {
  getIndustryProfileVersionsContentProfilesIndustryKeyVersionsGet,
  getSizeProfileVersionsContentProfilesSizeKeyVersionsGet,
  listIndustryProfilesContentProfilesIndustryGet,
  listSizeProfilesContentProfilesSizeGet,
  restoreIndustryProfileDefaultContentProfilesIndustryKeyRestoreDefaultPost,
  restoreIndustryProfileVersionContentProfilesIndustryKeyVersionsVersionNumberRestorePost,
  restoreSizeProfileDefaultContentProfilesSizeKeyRestoreDefaultPost,
  restoreSizeProfileVersionContentProfilesSizeKeyVersionsVersionNumberRestorePost,
  updateIndustryProfileContentProfilesIndustryKeyPatch,
  updateSizeProfileContentProfilesSizeKeyPatch,
  type SizeProfileResponse,
} from "@/lib/content/api";
import { useLoad } from "@/lib/content/useLoad";

/** The icon tile and title in a group card's header (the icons are the sidebar's inline SVGs). */
function GroupTitle({ icon, children }: Readonly<{ icon: string; children: string }>) {
  return (
    <span className="profile-group-title">
      <span className="profile-tile" aria-hidden="true">
        <NavIcon iconKey={icon} />
      </span>
      <span>{children}</span>
    </span>
  );
}

/** Words for a size profile's employee range ("1 to 200 employees", "more than 1,000"). */
function rangeText(profile: SizeProfileResponse): string {
  if (profile.max_employees === null) {
    return `Leads with more than ${(profile.min_employees - 1).toLocaleString("en-US")} employees.`;
  }
  return `Leads with ${profile.min_employees.toLocaleString("en-US")} to ${profile.max_employees.toLocaleString("en-US")} employees.`;
}

/** Renders both profile lists with the voice and structure links. */
export default function ProfilesScreen() {
  const isAdmin = useCurrentUser().role === "admin";
  const sizes = useLoad(() => listSizeProfilesContentProfilesSizeGet());
  const industries = useLoad(() => listIndustryProfilesContentProfilesIndustryGet());

  return (
    <section className="profiles-section">
      <div className="section-header">
        <h2>Segment profiles</h2>
        {/* No "New profile" button: the nine size and industry profiles are fixed (D-085), and
            the server has no create or delete call. */}
      </div>
      <p>
        Each lead&apos;s email is written with the voice above, the profile for its company size and
        the profile for its industry.{" "}
        {isAdmin ? "You can edit every profile here." : "Only an admin can change them."} Size
        ranges and names are fixed.
      </p>

      <div className="profile-groups">
        <Accordion title={<GroupTitle icon="/leads">Company size</GroupTitle>} headingLevel={3} defaultOpen>
        {sizes.loading && <p aria-live="polite">Loading…</p>}
        {sizes.error && (
          <p className="notice notice-error" role="alert">
            {sizes.error}
          </p>
        )}
        {sizes.data?.profiles.map((profile) => (
          <ProfileCard
            key={profile.id}
            profile={profile}
            subtitle={rangeText(profile)}
            groupName="Company size"
            isAdmin={isAdmin}
            calls={{
              update: (body) =>
                updateSizeProfileContentProfilesSizeKeyPatch({ path: { key: profile.key }, body }),
              restore: () =>
                restoreSizeProfileDefaultContentProfilesSizeKeyRestoreDefaultPost({
                  path: { key: profile.key },
                }),
              restoreVersion: (versionNumber) =>
                restoreSizeProfileVersionContentProfilesSizeKeyVersionsVersionNumberRestorePost({
                  path: { key: profile.key, version_number: versionNumber },
                }),
              versions: () =>
                getSizeProfileVersionsContentProfilesSizeKeyVersionsGet({
                  path: { key: profile.key },
                }),
            }}
          />
        ))}
        </Accordion>

        <Accordion title={<GroupTitle icon="/dashboard">Industry</GroupTitle>} headingLevel={3} defaultOpen>
        {industries.loading && <p aria-live="polite">Loading…</p>}
        {industries.error && (
          <p className="notice notice-error" role="alert">
            {industries.error}
          </p>
        )}
        {industries.data?.profiles.map((profile) => (
          <ProfileCard
            key={profile.id}
            profile={profile}
            groupName="Industry"
            subtitle={
              profile.key === "general"
                ? "Used when a lead's industry has no profile of its own."
                : "Used for leads in this industry."
            }
            isAdmin={isAdmin}
            calls={{
              update: (body) =>
                updateIndustryProfileContentProfilesIndustryKeyPatch({
                  path: { key: profile.key },
                  body,
                }),
              restore: () =>
                restoreIndustryProfileDefaultContentProfilesIndustryKeyRestoreDefaultPost({
                  path: { key: profile.key },
                }),
              restoreVersion: (versionNumber) =>
                restoreIndustryProfileVersionContentProfilesIndustryKeyVersionsVersionNumberRestorePost(
                  { path: { key: profile.key, version_number: versionNumber } },
                ),
              versions: () =>
                getIndustryProfileVersionsContentProfilesIndustryKeyVersionsGet({
                  path: { key: profile.key },
                }),
            }}
          />
        ))}
        </Accordion>
      </div>
    </section>
  );
}
