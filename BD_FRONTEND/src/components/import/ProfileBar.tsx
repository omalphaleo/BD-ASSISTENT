"use client";

/**
 * Source profile bar shown above the column-mapping table (D-114, D-040, D-078).
 *
 * Needed so every BD user (rep, manager, admin) can pick a saved source profile right where they
 * map columns. Top-right is the "Use existing profile" button with the active profile's name
 * beside it; it opens a picker and is disabled while no profile exists. After a successful mapping
 * save, CreateProfileSection offers to create a source profile from that mapping and hands the new
 * profile back through `addedProfile`. The admin-only "Manage profiles" button sits beside the
 * picker. The import's saved default country is retained when a profile is selected, but is not
 * editable here. Profiles only ever suggest mappings; nothing is applied until the user picks one.
 * Rules are enforced by the server.
 */
import { useEffect, useState } from "react";

import "@/lib/api-client";
import {
  listProfileOptionsImportsProfilesGet,
  setImportProfileImportsImportIdProfilePut,
} from "@/lib/api/sdk.gen";
import type { ProfileOptionResponse, ProfileSuggestionResponse } from "@/lib/api/types.gen";
import { useCurrentUser } from "@/lib/auth-context";
import { errorMessage } from "@/lib/import/errors";

import SourceProfilesAdmin from "@/components/import/SourceProfilesAdmin";

const NO_PROFILES_TIP = "No saved profiles yet";

type Props = Readonly<{
  importId: string;
  suggestions: ProfileSuggestionResponse[];
  initialProfileId: string | null;
  initialCountry: string | null;
  /** Called after the server accepted a profile choice, so the table reloads its suggestions. */
  onApplied: (profileId: string) => Promise<void>;
  disabled?: boolean;
  /** A profile just created below the mapping: added to the picker and selected (T-291). */
  addedProfile?: ProfileOptionResponse | null;
}>;

/** Renders the match banner and source-profile controls. */
export default function ProfileBar({
  importId,
  suggestions,
  initialProfileId,
  initialCountry,
  onApplied,
  disabled = false,
  addedProfile = null,
}: Props) {
  const user = useCurrentUser();
  const [profiles, setProfiles] = useState<ProfileOptionResponse[]>([]);
  const [profileId, setProfileId] = useState(initialProfileId ?? "");
  const country = initialCountry ?? "";
  // One panel at a time under the controls row (T-242).
  const [panel, setPanel] = useState<"none" | "pick" | "manage">("none");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Done while rendering (React's "adjust state on prop change" pattern): a profile created
  // below the mapping joins the picker and becomes the selected one at once.
  const [handledAddedId, setHandledAddedId] = useState<string | null>(null);
  if (addedProfile && addedProfile.id !== handledAddedId) {
    setHandledAddedId(addedProfile.id);
    setProfiles((current) =>
      current.some((profile) => profile.id === addedProfile.id) ? current : [...current, addedProfile],
    );
    setProfileId(addedProfile.id);
  }

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const options = await listProfileOptionsImportsProfilesGet();
      if (cancelled) return;
      if (options.data) {
        // Keep a profile added while this request was in flight.
        const loaded = options.data;
        setProfiles((current) => [
          ...loaded,
          ...current.filter((profile) => !loaded.some((item) => item.id === profile.id)),
        ]);
      } else setError(errorMessage(options.error, options.response));
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, []);

  /** Sends the profile and country to the server; resolves to an error message or null. */
  async function sendChoice(nextProfileId: string, nextCountry: string): Promise<string | null> {
    const result = await setImportProfileImportsImportIdProfilePut({
      path: { import_id: importId },
      body: {
        source_profile_id: nextProfileId || null,
        default_country: nextCountry.trim() || null,
      },
    });
    return result.data ? null : errorMessage(result.error, result.response);
  }

  // Tell the server about a profile created below the mapping (its mapping is already saved, so
  // the table is not reloaded and the user's edits stay).
  useEffect(() => {
    if (!addedProfile) return;
    let cancelled = false;
    async function select(profile: ProfileOptionResponse) {
      const failure = await sendChoice(profile.id, country);
      if (!cancelled && failure) setError(failure);
    }
    void select(addedProfile);
    return () => {
      cancelled = true;
    };
    // Only a new profile triggers this.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [addedProfile?.id]);

  /** Picks a profile (or none) and reloads the table so its saved columns show at once. */
  async function choose(nextProfileId: string) {
    setError(null);
    setBusy(true);
    const failure = await sendChoice(nextProfileId, country);
    if (failure) {
      setError(failure);
    } else {
      setProfileId(nextProfileId);
      setPanel("none");
      await onApplied(nextProfileId);
    }
    setBusy(false);
  }

  const off = busy || disabled;
  const noProfiles = profiles.length === 0;
  const activeName = profiles.find((profile) => profile.id === profileId)?.name;
  return (
    <section className="profile-bar" aria-label="Source profile settings">
      {suggestions.map((suggestion) => (
        <div className="match-callout" key={suggestion.source_profile_id}>
          <div>
            <strong>{suggestion.name}</strong>{" "}
            <span className="badge badge-ok">{Math.round(suggestion.overlap * 100)}% match</span>
          </div>
          <button
            className="button button-secondary"
            type="button"
            disabled={off || suggestion.source_profile_id === profileId}
            onClick={() => void choose(suggestion.source_profile_id)}
          >
            Use this profile
          </button>
        </div>
      ))}
      <div className="profile-bar-top">
        {activeName && (
          <span className="profile-active">
            Profile: <strong>{activeName}</strong>
          </span>
        )}
        <div className="profile-picker">
          {/* aria-disabled (not disabled) so the "No saved profiles yet" tooltip still shows. */}
          <button
            id="existing-profile-trigger"
            className={`button button-secondary${noProfiles ? " button-muted" : ""}`}
            type="button"
            aria-disabled={noProfiles ? "true" : undefined}
            aria-expanded={noProfiles ? undefined : panel === "pick"}
            aria-controls={noProfiles ? undefined : "existing-profile-options"}
            title={noProfiles ? NO_PROFILES_TIP : undefined}
            disabled={!noProfiles && off}
            onClick={() => {
              if (!noProfiles) setPanel(panel === "pick" ? "none" : "pick");
            }}
          >
            Use existing profile
          </button>
          {panel === "pick" && !noProfiles && (
            <div
              id="existing-profile-options"
              className="profile-picker-dropdown"
              role="group"
              aria-label="Existing source profiles"
            >
              {profiles.map((profile) => (
                <button
                  key={profile.id}
                  className="button button-secondary profile-picker-option"
                  type="button"
                  aria-pressed={profile.id === profileId}
                  disabled={off || profile.id === profileId}
                  onClick={() => void choose(profile.id)}
                >
                  {profile.name}
                </button>
              ))}
              <button
                className="button button-secondary profile-picker-option"
                type="button"
                aria-pressed={!profileId}
                disabled={off || !profileId}
                onClick={() => void choose("")}
              >
                No profile (built-in column names)
              </button>
            </div>
          )}
        </div>
        {user.role === "admin" && (
          <button
            className="button button-secondary"
            type="button"
            aria-expanded={panel === "manage"}
            onClick={() => setPanel(panel === "manage" ? "none" : "manage")}
          >
            Manage profiles
          </button>
        )}
      </div>
      {panel === "manage" && user.role === "admin" && (
        <div className="profile-bar-panel">
          <SourceProfilesAdmin showCreate={false} />
        </div>
      )}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}
