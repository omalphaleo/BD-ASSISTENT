"use client";

/**
 * Source profile bar shown above the column-mapping table (D-114, D-040, D-078).
 *
 * Needed so every BD user (rep, manager, admin) can pick, create and update a source profile
 * right where they map columns, instead of in a separate wizard step or an admin page. It shows
 * the matched-profile suggestion, the profile dropdown, the default country and an inline
 * "create new source profile" form. Profiles only ever suggest mappings; nothing is applied until
 * the user picks one. Rules (unique names, valid defaults) are enforced by the server.
 */
import { useEffect, useState, type FormEvent } from "react";

import "@/lib/api-client";
import {
  createSourceProfileSourceProfilesPost,
  listProfileOptionsImportsProfilesGet,
  setImportProfileImportsImportIdProfilePut,
} from "@/lib/api/sdk.gen";
import type { ProfileOptionResponse, ProfileSuggestionResponse } from "@/lib/api/types.gen";
import { useCurrentUser } from "@/lib/auth-context";
import { errorMessage } from "@/lib/import/errors";

import SourceProfilesAdmin from "@/components/import/SourceProfilesAdmin";

type Props = Readonly<{
  importId: string;
  suggestions: ProfileSuggestionResponse[];
  initialProfileId: string | null;
  initialCountry: string | null;
  /** Called after the server accepted a profile choice, so the table reloads its suggestions. */
  onApplied: () => Promise<void>;
  /**
   * Saves the table's current mapping, then stores it as the profile's defaults.
   * Resolves to an error message, or null on success.
   */
  saveCurrentAs: (profileId: string) => Promise<string | null>;
  disabled?: boolean;
}>;

/** Renders the profile suggestion, dropdown, default country and the create-profile form. */
export default function ProfileBar({
  importId,
  suggestions,
  initialProfileId,
  initialCountry,
  onApplied,
  saveCurrentAs,
  disabled = false,
}: Props) {
  const user = useCurrentUser();
  const [profiles, setProfiles] = useState<ProfileOptionResponse[]>([]);
  const [profileId, setProfileId] = useState(initialProfileId ?? "");
  const [country, setCountry] = useState(initialCountry ?? "");
  // One panel at a time under the controls row, so create and manage never stack (T-242).
  const [panel, setPanel] = useState<"none" | "create" | "manage">("none");
  const [name, setName] = useState("");
  const [layout, setLayout] = useState("");
  const [saveMapping, setSaveMapping] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const options = await listProfileOptionsImportsProfilesGet();
      if (cancelled) return;
      if (options.data) setProfiles(options.data);
      else setError(errorMessage(options.error, options.response));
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

  /** Picks a profile (or none) and reloads the table so its saved columns show at once. */
  async function choose(nextProfileId: string) {
    setError(null);
    setNotice(null);
    setBusy(true);
    const failure = await sendChoice(nextProfileId, country);
    if (failure) {
      setError(failure);
    } else {
      setProfileId(nextProfileId);
      await onApplied();
    }
    setBusy(false);
  }

  /** Saves the default country with the current profile when the field loses focus. */
  async function saveCountry() {
    setError(null);
    const failure = await sendChoice(profileId, country);
    if (failure) setError(failure);
  }

  /** Creates a profile, optionally stores the current mapping in it, and selects it. */
  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setNotice(null);
    setBusy(true);
    const created = await createSourceProfileSourceProfilesPost({
      body: { name: name.trim(), layout: layout.trim() },
    });
    if (!created.data) {
      setError(errorMessage(created.error, created.response));
      setBusy(false);
      return;
    }
    const profile = created.data;
    setProfiles((current) => [...current, { id: profile.id, name: profile.name, layout: profile.layout }]);
    // Saving the mapping first keeps the user's unsaved edits; reloading would replace them.
    const failure = saveMapping ? await saveCurrentAs(profile.id) : null;
    const chosen = failure ?? (await sendChoice(profile.id, country));
    if (chosen) {
      setError(chosen);
    } else {
      setProfileId(profile.id);
      setPanel("none");
      setName("");
      setLayout("");
      setNotice(`Created "${profile.name}" and selected it.`);
      if (!saveMapping) await onApplied();
    }
    setBusy(false);
  }

  /** Stores the table's current mapping as the selected profile's defaults. */
  async function updateProfile() {
    setError(null);
    setNotice(null);
    setBusy(true);
    const failure = await saveCurrentAs(profileId);
    if (failure) setError(failure);
    else setNotice("Profile updated with the current mapping.");
    setBusy(false);
  }

  const off = busy || disabled;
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
      <div className="profile-bar-row">
        <label className="field">
          <span>Source profile</span>
          <select
            value={profileId}
            disabled={off}
            onChange={(event) => void choose(event.target.value)}
          >
            <option value="">No profile (built-in column names)</option>
            {profiles.map((profile) => (
              <option key={profile.id} value={profile.id}>
                {profile.name}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Default country (optional)</span>
          <input
            value={country}
            disabled={off}
            onChange={(event) => setCountry(event.target.value)}
            onBlur={() => void saveCountry()}
          />
        </label>
        <button
          className="button button-secondary"
          type="button"
          aria-expanded={panel === "create"}
          disabled={off}
          onClick={() => setPanel(panel === "create" ? "none" : "create")}
        >
          + Create new source profile
        </button>
        {/* Renaming and deactivating a shared profile is admin-only; the server enforces it. */}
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
        {profileId && (
          <button
            className="button button-secondary"
            type="button"
            disabled={off}
            onClick={() => void updateProfile()}
          >
            Update this profile with the current mapping
          </button>
        )}
      </div>
      {panel === "create" && (
        <form className="profile-bar-panel profile-create" onSubmit={(event) => void create(event)}>
          <label className="field">
            <span>Name</span>
            <input value={name} required maxLength={255} onChange={(e) => setName(e.target.value)} />
          </label>
          <label className="field">
            <span>Layout label</span>
            <input
              value={layout}
              required
              maxLength={60}
              onChange={(e) => setLayout(e.target.value)}
            />
          </label>
          <label className="field-inline">
            <input
              type="checkbox"
              checked={saveMapping}
              onChange={(e) => setSaveMapping(e.target.checked)}
            />{" "}
            Save the current column mappings into this profile
          </label>
          <div className="form-actions">
            <button className="button" type="submit" disabled={off || !name.trim() || !layout.trim()}>
              {busy ? "Creating…" : "Create profile"}
            </button>
            <button
              className="button button-secondary"
              type="button"
              disabled={busy}
              onClick={() => setPanel("none")}
            >
              Cancel
            </button>
          </div>
        </form>
      )}
      {panel === "manage" && user.role === "admin" && (
        <div className="profile-bar-panel">
          <SourceProfilesAdmin showCreate={false} />
        </div>
      )}
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
    </section>
  );
}
