"use client";

/**
 * One size or industry profile: read-only text, or an editor for admins (task M4-A5, D-085).
 *
 * Needed so the Profiles page shows nine profiles with the same behaviour (five guidance texts,
 * save, restore default, history) without nine copies of the form. The calls are passed in, so
 * the same card serves both kinds. The role only chooses the layout (D-113); the server
 * enforces who may save or restore, and a refusal appears as a message.
 */
import { useId, useState, type FormEvent } from "react";

import AiAssistBar, { aiTargetClass, useAiAssist } from "@/components/content/AiAssistBar";
import Notice, { type NoticeMessage } from "@/components/content/Notice";
import RestoreDefaultButton from "@/components/content/RestoreDefaultButton";
import VersionHistory from "@/components/content/VersionHistory";
import type { ConfigVersionListResponse, ProfileGuidanceUpdate } from "@/lib/content/api";
import { changedFields, PROFILE_FIELDS } from "@/lib/content/config";
import { describeContentFailure } from "@/lib/content/messages";
import type { LoadResult } from "@/lib/content/useLoad";

// One shared sizing rule for every profile, size or industry (T-219): the two long texts get the
// taller box and the example phrases (one per line) a medium one. The heights live in globals.css.
const TALL_FIELDS: ReadonlySet<string> = new Set(["pain_points", "offerings"]);
const PHRASES_FIELD = "example_phrases";

function fieldSizeClass(name: string): string {
  if (TALL_FIELDS.has(name)) return "field-profile-tall";
  if (name === PHRASES_FIELD) return "field-profile-phrases";
  return "";
}

/** The guidance texts every profile has, whatever its kind. */
export type ProfileTexts = {
  pain_points: string;
  offerings: string;
  tone: string;
  avoid: string;
  example_phrases: string;
};

/** The three calls the card makes for one profile. */
export type ProfileCalls<P> = {
  update: (body: ProfileGuidanceUpdate) => Promise<LoadResult<P>>;
  restore: () => Promise<LoadResult<P>>;
  /** Sets the profile back to an earlier version (admin only; the server decides). */
  restoreVersion: (versionNumber: number) => Promise<LoadResult<P>>;
  versions: () => Promise<LoadResult<ConfigVersionListResponse>>;
};

function textsOf(profile: ProfileTexts): ProfileTexts {
  return {
    pain_points: profile.pain_points,
    offerings: profile.offerings,
    tone: profile.tone,
    avoid: profile.avoid,
    example_phrases: profile.example_phrases,
  };
}

/** Renders one profile; `subtitle` names the lead range it applies to. */
export default function ProfileCard<P extends ProfileTexts & { name: string }>({
  profile,
  subtitle,
  isAdmin,
  calls,
}: Readonly<{ profile: P; subtitle: string; isAdmin: boolean; calls: ProfileCalls<P> }>) {
  // The last saved values: the starting point for "what changed", updated after each save.
  const [saved, setSaved] = useState<ProfileTexts>(textsOf(profile));
  const [draft, setDraft] = useState<ProfileTexts>(textsOf(profile));
  const [notice, setNotice] = useState<NoticeMessage | null>(null);
  const [busy, setBusy] = useState(false);
  const [historyKey, setHistoryKey] = useState(0);
  const [open, setOpen] = useState(false);
  const bodyId = useId();

  // One AI assist bar for the whole profile; the segment name is background for the AI.
  const ai = useAiAssist({
    section: "segment_profile",
    fields: PROFILE_FIELDS,
    values: draft,
    apply: (values) => setDraft((current) => ({ ...current, ...values })),
    context: { segment: `${profile.name} (${subtitle})` },
  });

  const changes = changedFields(saved, draft);
  const hasChanges = Object.keys(changes).length > 0;

  async function run(call: Promise<LoadResult<P>>, success: string) {
    setBusy(true);
    setNotice(null);
    const result = await call;
    setBusy(false);
    if (!result.data) {
      setNotice({
        kind: "error",
        text: describeContentFailure(result.response?.status, result.error),
      });
      return;
    }
    const texts = textsOf(result.data);
    setSaved(texts);
    setDraft(texts);
    setNotice({ kind: "success", text: success });
    setHistoryKey((key) => key + 1);
  }

  function handleSave(event: FormEvent) {
    event.preventDefault();
    void run(calls.update(changes as ProfileGuidanceUpdate), `${profile.name} saved.`);
  }

  /** Throws away unsaved edits and closes the drawer. */
  function cancel() {
    setDraft(saved);
    setNotice(null);
    setOpen(false);
  }

  return (
    <article className="profile-row">
      {/* The whole row is the toggle; it shows the name and who the profile applies to. */}
      <h3 className="accordion-heading">
        <button
          type="button"
          className="accordion-header"
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={() => setOpen(!open)}
        >
          <span className="accordion-title">
            <span className="profile-name">{profile.name}</span>
            <span className="muted">{subtitle}</span>
          </span>
          <span className="accordion-toggle">
            {open ? "Close ▴" : isAdmin ? "Edit ▾" : "View ▾"}
          </span>
        </button>
      </h3>
      {open && (
        <div className="profile-drawer" id={bodyId}>
          {isAdmin ? (
            <form onSubmit={handleSave} aria-label={`Edit ${profile.name}`}>
              <AiAssistBar ai={ai} />
              <div className="profile-fields-grid">
                {PROFILE_FIELDS.map((field) => (
                  <label
                    className={`field ${fieldSizeClass(field.name)} ${aiTargetClass(ai, field.name)}`}
                    key={field.name}
                  >
                    <span className="field-label-row">
                      {field.label}
                      {aiTargetClass(ai, field.name) && (
                        <span className="ai-target-badge">AI will update</span>
                      )}
                    </span>
                    <textarea
                      rows={2}
                      value={draft[field.name]}
                      onChange={(event) => setDraft({ ...draft, [field.name]: event.target.value })}
                    />
                  </label>
                ))}
              </div>
              <Notice message={notice} />
              <div className="card-footer">
                <button className="button" type="submit" disabled={busy || !hasChanges}>
                  Save {profile.name}
                </button>
                <RestoreDefaultButton
                  label={`Restore default for ${profile.name}`}
                  busy={busy}
                  onConfirm={() =>
                    void run(calls.restore(), `${profile.name} restored to the default.`)
                  }
                />
                <button className="button button-secondary" type="button" onClick={cancel}>
                  Cancel
                </button>
                <VersionHistory
                  load={calls.versions}
                  refreshKey={String(historyKey)}
                  inline
                  busy={busy}
                  onRestore={(versionNumber) =>
                    void run(
                      calls.restoreVersion(versionNumber),
                      `${profile.name} restored to v${versionNumber}.`,
                    )
                  }
                />
              </div>
            </form>
          ) : (
            <>
              <dl className="read-only">
                {PROFILE_FIELDS.map((field) => (
                  <div key={field.name}>
                    <dt>{field.label}</dt>
                    <dd>{saved[field.name] || <span className="empty-value">Not set</span>}</dd>
                  </div>
                ))}
              </dl>
              <div className="card-footer">
                <button className="button button-secondary" type="button" onClick={cancel}>
                  Close
                </button>
                <VersionHistory load={calls.versions} refreshKey={String(historyKey)} inline />
              </div>
            </>
          )}
        </div>
      )}
    </article>
  );
}
