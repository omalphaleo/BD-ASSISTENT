"use client";

/**
 * Post-save popup for making the current import mapping into a source profile (T-292, D-114).
 *
 * Needed so a user can choose whether to save a mapping, then name the new profile only after
 * opting in. It creates the profile, saves the current mapping as its defaults, and reports the
 * new profile so the top bar selects it. Name rules (required, unique) are enforced by the server;
 * its message is shown under the field. Any role may create profiles (D-114).
 */
import { useState, type FormEvent } from "react";

import "@/lib/api-client";
import { createSourceProfileSourceProfilesPost } from "@/lib/api/sdk.gen";
import type { ProfileOptionResponse } from "@/lib/api/types.gen";
import { errorMessage } from "@/lib/import/errors";

// The server's layout label is limited to 60 characters; it is only a free label, so the name is
// reused for it instead of asking for a second field.
const MAX_LAYOUT_LENGTH = 60;
const MAX_NAME_LENGTH = 255;

type Props = Readonly<{
  /** How many columns currently map to a lead field; creating needs at least one. */
  mappedColumns: number;
  /**
   * Saves the table's current mapping, then stores it as the profile's defaults.
   * Resolves to an error message, or null on success.
   */
  saveCurrentAs: (profileId: string) => Promise<string | null>;
  /** Called with the new profile so the top bar adds and selects it. */
  onCreated: (profile: ProfileOptionResponse) => void;
  /** Hides the offer when the user declines. */
  onDismiss: () => void;
  disabled?: boolean;
}>;

/** Asks whether to create a profile, then collects its name and saves it. */
export default function CreateProfileSection({
  mappedColumns,
  saveCurrentAs,
  onCreated,
  onDismiss,
  disabled = false,
}: Props) {
  const [name, setName] = useState("");
  const [nameError, setNameError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [phase, setPhase] = useState<"offer" | "name" | "complete">("offer");

  const trimmed = name.trim();
  const canCreate = trimmed !== "" && mappedColumns > 0 && !busy && !disabled;

  /** Creates the named profile and saves the current mapping as its defaults. */
  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canCreate) return;
    setNameError(null);
    setSaveError(null);
    setSaved(null);
    setBusy(true);
    const created = await createSourceProfileSourceProfilesPost({
      body: { name: trimmed, layout: trimmed.slice(0, MAX_LAYOUT_LENGTH) },
    });
    if (!created.data) {
      // "Name taken" and other name rules belong under the field.
      setNameError(errorMessage(created.error, created.response));
      setBusy(false);
      return;
    }
    const profile = { id: created.data.id, name: created.data.name, layout: created.data.layout };
    // The profile exists now, so it is offered even if storing the mapping fails below.
    const failure = await saveCurrentAs(profile.id);
    onCreated(profile);
    if (failure) {
      setSaveError(`The profile was created but its mapping was not saved: ${failure}`);
    } else {
      setSaved(`Profile saved: ${profile.name}`);
    }
    setPhase("complete");
    setBusy(false);
  }

  return (
    <div className="modal-backdrop">
    <section
      className="profile-create-section"
      role="dialog"
      aria-modal="true"
      aria-label="Create source profile"
    >
      {phase === "offer" && (
        <>
          <h3>Create a source profile?</h3>
          <p>Would you like to save this mapping as a reusable source profile?</p>
          <div className="form-actions">
            <button
              className="button"
              type="button"
              disabled={disabled}
              onClick={() => setPhase("name")}
            >
              Yes, create profile
            </button>
            <button
              className="button button-secondary"
              type="button"
              disabled={disabled}
              onClick={onDismiss}
            >
              Not now
            </button>
          </div>
        </>
      )}
      {phase === "name" && (
        <form onSubmit={(event) => void create(event)}>
          <h3>Create source profile</h3>
          <label className="field">
            <span>Profile name</span>
            <input
              value={name}
              maxLength={MAX_NAME_LENGTH}
              disabled={busy || disabled}
              aria-invalid={nameError ? true : undefined}
              onChange={(event) => {
                setName(event.target.value);
                setNameError(null);
              }}
            />
          </label>
          {nameError && <p role="alert">{nameError}</p>}
          <div className="form-actions">
            <button className="button" type="submit" disabled={!canCreate}>
              {busy ? "Creating…" : "Save source profile"}
            </button>
            <button
              className="button button-secondary"
              type="button"
              disabled={busy || disabled}
              onClick={() => setPhase("offer")}
            >
              Back
            </button>
          </div>
          {mappedColumns === 0 && (
            <p className="muted">Map at least one column to save a profile.</p>
          )}
        </form>
      )}
      {phase === "complete" && (
        <>
          <h3>Source profile created</h3>
          {saveError && <p role="alert">{saveError}</p>}
          {saved && <p role="status">{saved}</p>}
          <div className="form-actions">
            <button className="button" type="button" onClick={onDismiss}>
              Close
            </button>
          </div>
        </>
      )}
    </section>
    </div>
  );
}
