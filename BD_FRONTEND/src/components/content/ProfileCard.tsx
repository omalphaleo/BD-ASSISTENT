"use client";

/**
 * One size or industry profile: read-only text, or an editor for admins (task M4-A5, D-085).
 *
 * Needed so the Profiles page shows nine profiles with the same behaviour (five guidance texts,
 * per-field AI assist, edit and save, restore default, history) without nine copies of the form.
 * The calls are passed in, so the same card serves size and industry profiles. The server enforces
 * who may save or restore, and a refusal appears as a message. T-234: the row stays compact and its
 * form opens in the shared Dialog instead of expanding below the row.
 */
import { useEffect, useRef, useState, type FormEvent } from "react";

import EditableField from "@/components/content/EditableField";
import FieldAiAssist from "@/components/content/FieldAiAssist";
import Notice, { type NoticeMessage } from "@/components/content/Notice";
import RestoreDefaultButton from "@/components/content/RestoreDefaultButton";
import VersionHistory from "@/components/content/VersionHistory";
import Dialog from "@/components/ui/Dialog";
import type { ConfigVersionListResponse, ProfileGuidanceUpdate } from "@/lib/content/api";
import { changedFields, PROFILE_FIELDS } from "@/lib/content/config";
import { describeContentFailure } from "@/lib/content/messages";
import type { LoadResult } from "@/lib/content/useLoad";

// One shared sizing rule for every profile, size or industry (T-219): the two long texts get the
// taller box and the example phrases (one per line) a medium one. The heights live in globals.css.
const TALL_FIELDS: ReadonlySet<string> = new Set(["pain_points", "offerings"]);
const PHRASES_FIELD = "example_phrases";
const MAX_CONTEXT_VALUE_LENGTH = 1500;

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

/** Adds the segment identity and other saved guidance as context for one field's assist request. */
function assistContext(
  profileName: string,
  subtitle: string,
  values: ProfileTexts,
  targetName: keyof ProfileTexts,
): Record<string, string> {
  const context: Record<string, string> = {
    segment: `${profileName} (${subtitle})`,
  };
  for (const field of PROFILE_FIELDS) {
    if (field.name === targetName) continue;
    const text = values[field.name].trim();
    if (text !== "") context[field.label] = text.slice(0, MAX_CONTEXT_VALUE_LENGTH);
  }
  return context;
}

/** Renders one profile; AI-changed boxes stay highlighted until undone or a later successful run. */
export default function ProfileCard<P extends ProfileTexts & { name: string }>({
  profile,
  subtitle,
  groupName,
  isAdmin,
  calls,
}: Readonly<{
  profile: P;
  subtitle: string;
  /** The card's group ("Company size", "Industry"), shown above the profile name in the dialog. */
  groupName: string;
  isAdmin: boolean;
  calls: ProfileCalls<P>;
}>) {
  // The last saved values: the starting point for "what changed", updated after each save.
  const [saved, setSaved] = useState<ProfileTexts>(textsOf(profile));
  const [draft, setDraft] = useState<ProfileTexts>(textsOf(profile));
  const [notice, setNotice] = useState<NoticeMessage | null>(null);
  const [busy, setBusy] = useState(false);
  const [historyKey, setHistoryKey] = useState(0);
  const [open, setOpen] = useState(false);
  const formRef = useRef<HTMLFormElement>(null);

  // T-243: the dialog's text boxes show all their text. Browsers with `field-sizing: content` do it
  // in CSS; for the others set each box's height from its scrollHeight when the dialog opens, when a
  // draft changes and when the window width changes.
  useEffect(() => {
    if (!open || (typeof CSS !== "undefined" && CSS.supports("field-sizing", "content"))) return;
    function fit() {
      formRef.current?.querySelectorAll("textarea").forEach((box) => {
        box.style.height = "auto";
        box.style.height = `${box.scrollHeight}px`;
      });
    }
    fit();
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, [open, draft]);

  const changes = changedFields(saved, draft);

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

  /**
   * Saves one box only (T-252). Other boxes keep their unsaved edits: only this box's saved and
   * draft text are updated from the server's answer. Resolves true on success.
   */
  async function handleSaveField(name: keyof ProfileTexts, label: string): Promise<boolean> {
    setBusy(true);
    setNotice(null);
    const result = await calls.update({ [name]: draft[name] } as ProfileGuidanceUpdate);
    setBusy(false);
    if (!result.data) {
      setNotice({
        kind: "error",
        text: describeContentFailure(result.response?.status, result.error),
      });
      return false;
    }
    const answer = textsOf(result.data);
    setSaved((existing) => ({ ...existing, [name]: answer[name] }));
    setDraft((existing) => ({ ...existing, [name]: answer[name] }));
    setNotice({ kind: "success", text: `${label} saved.` });
    setHistoryKey((key) => key + 1);
    return true;
  }

  /** Throws away unsaved edits and closes the dialog. */
  function cancel() {
    setDraft(saved);
    setNotice(null);
    setOpen(false);
  }

  const form = isAdmin ? (
    <form
      ref={formRef}
      className="profile-dialog-form"
      onSubmit={(event: FormEvent) => event.preventDefault()}
      aria-label={`Edit ${profile.name}`}
    >
      <div className="profile-fields-grid">
        {PROFILE_FIELDS.map((field) => (
          <FieldAiAssist
            key={field.name}
            section="segment_profile"
            field={field}
            values={{ [field.name]: draft[field.name] }}
            context={assistContext(profile.name, subtitle, draft, field.name)}
            onApply={(text) => setDraft((current) => ({ ...current, [field.name]: text }))}
          >
            {(aiChanged, aiAction) => (
              <EditableField
                label={field.label}
                value={draft[field.name]}
                beforeEdit={aiAction}
                className={[fieldSizeClass(field.name), aiChanged ? "field-ai-changed" : ""]
                  .filter(Boolean)
                  .join(" ")}
                dirty={field.name in changes}
                busy={busy}
                onChange={(text) => setDraft((current) => ({ ...current, [field.name]: text }))}
                onRevert={() =>
                  setDraft((current) => ({ ...current, [field.name]: saved[field.name] }))
                }
                onSave={() => handleSaveField(field.name, field.label)}
              />
            )}
          </FieldAiAssist>
        ))}
      </div>
      <Notice message={notice} />
      <VersionHistory
        load={calls.versions}
        refreshKey={String(historyKey)}
        inline
        flyout
        busy={busy}
        onRestore={(versionNumber) =>
          void run(calls.restoreVersion(versionNumber), `${profile.name} restored to v${versionNumber}.`)
        }
      />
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
      <VersionHistory load={calls.versions} refreshKey={String(historyKey)} inline flyout />
    </>
  );

  return (
    <article className="profile-row">
      {/* The whole row opens the dialog; it shows the name and who the profile applies to. */}
      <h3 className="accordion-heading">
        <button
          type="button"
          className="accordion-header"
          aria-haspopup="dialog"
          onClick={() => setOpen(true)}
        >
          <span className="accordion-title">
            <span className="profile-name">{profile.name}</span>
            <span className="muted">{subtitle}</span>
          </span>
          <span className="accordion-toggle">{isAdmin ? "Edit" : "View"}</span>
        </button>
      </h3>
      {open && (
        <Dialog
          title={profile.name}
          description={groupName}
          size="wide"
          closeLabel="Close"
          // Unsaved edits must not be lost to a stray click outside; Escape, X and Cancel discard them.
          dismissOnBackdrop={Object.keys(changes).length === 0}
          onClose={cancel}
          footer={
            isAdmin ? (
              <>
                <RestoreDefaultButton
                  label={`Restore default for ${profile.name}`}
                  busy={busy}
                  onConfirm={() => void run(calls.restore(), `${profile.name} restored to the default.`)}
                />
                <button className="button button-secondary" type="button" onClick={cancel}>
                  Cancel
                </button>
              </>
            ) : (
              <button className="button button-secondary" type="button" onClick={cancel}>
                Close
              </button>
            )
          }
        >
          {form}
        </Dialog>
      )}
    </article>
  );
}
