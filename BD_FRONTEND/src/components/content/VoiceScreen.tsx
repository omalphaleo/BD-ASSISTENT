"use client";

/**
 * The Voice screen: the global writing voice and its banned words (task M4-A5, D-085, D-113).
 *
 * Needed so every BD user can read the voice the AI writes in, and so an admin can edit it,
 * restore the built-in default and read the change history (D-112). Admins get the form; every
 * other role gets a read-only view. The role only chooses the layout: the server enforces who
 * may save or restore, and its refusal appears as a message.
 */
import Link from "next/link";
import { useState, type FormEvent } from "react";

import AiAssistBar, { aiTargetClass, useAiAssist } from "@/components/content/AiAssistBar";
import Notice, { type NoticeMessage } from "@/components/content/Notice";
import RestoreDefaultButton from "@/components/content/RestoreDefaultButton";
import VersionHistory from "@/components/content/VersionHistory";
import { useCurrentUser } from "@/lib/auth-context";
import {
  getVoiceContentVoiceGet,
  getVoiceVersionsContentVoiceVersionsGet,
  restoreVoiceDefaultContentVoiceRestoreDefaultPost,
  restoreVoiceVersionContentVoiceVersionsVersionNumberRestorePost,
  updateVoiceContentVoicePatch,
  type VoiceResponse,
  type VoiceUpdate,
} from "@/lib/content/api";
import {
  BANNED_WORDS_LABEL,
  changedFields,
  formatBannedWords,
  parseBannedWords,
  VOICE_FIELDS,
} from "@/lib/content/config";
import { describeContentFailure } from "@/lib/content/messages";
import { useLoad } from "@/lib/content/useLoad";

type VoiceDraft = {
  company_description: string;
  differentiator: string;
  tone: string;
  banned_words: string[];
};

function toDraft(voice: VoiceResponse): VoiceDraft {
  return {
    company_description: voice.company_description,
    differentiator: voice.differentiator,
    tone: voice.tone,
    banned_words: voice.banned_words,
  };
}

// The banned words are the voice's fourth box; the API calls it banned_words.
const BANNED_FIELD = { name: "banned_words", label: BANNED_WORDS_LABEL } as const;
const VOICE_ASSIST_FIELDS = [...VOICE_FIELDS, BANNED_FIELD];
// The long free-text boxes that need room to read without scrolling (T-208).
const TALL_FIELDS: ReadonlySet<string> = new Set(["company_description", "differentiator"]);

/** The editor (admin) or the read-only text (everyone else) of one loaded voice. */
function VoiceBody({
  voice,
  isAdmin,
  onChanged,
  historyKey,
}: Readonly<{
  voice: VoiceResponse;
  isAdmin: boolean;
  onChanged: () => void;
  historyKey: string;
}>) {
  // The last saved values: the starting point for "what changed", updated after each save.
  const [saved, setSaved] = useState<VoiceResponse>(voice);
  const [draft, setDraft] = useState<VoiceDraft>(toDraft(voice));
  const [bannedText, setBannedText] = useState(formatBannedWords(voice.banned_words));
  const [notice, setNotice] = useState<NoticeMessage | null>(null);
  const [busy, setBusy] = useState(false);

  // One AI assist bar for the whole voice card.
  const ai = useAiAssist({
    section: "voice",
    fields: VOICE_ASSIST_FIELDS,
    values: { ...draft, banned_words: bannedText },
    apply: (values) => {
      const { banned_words: banned, ...texts } = values;
      setDraft((current) => ({ ...current, ...texts }));
      if (banned !== undefined) setBannedText(banned);
    },
  });

  const current: VoiceDraft = { ...draft, banned_words: parseBannedWords(bannedText) };
  const changes = changedFields(toDraft(saved), current);
  const hasChanges = Object.keys(changes).length > 0;

  function adopt(result: VoiceResponse, text: string) {
    setSaved(result);
    setDraft(toDraft(result));
    setBannedText(formatBannedWords(result.banned_words));
    setNotice({ kind: "success", text });
    onChanged();
  }

  async function handleSave(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setNotice(null);
    const result = await updateVoiceContentVoicePatch({ body: changes as VoiceUpdate });
    setBusy(false);
    if (!result.data) {
      setNotice({ kind: "error", text: describeContentFailure(result.response?.status, result.error) });
      return;
    }
    adopt(result.data, "Voice saved.");
  }

  async function runRestore(
    call: Promise<{ data?: VoiceResponse; response?: Response; error?: unknown }>,
    success: string,
  ) {
    setBusy(true);
    setNotice(null);
    const result = await call;
    setBusy(false);
    if (!result.data) {
      setNotice({ kind: "error", text: describeContentFailure(result.response?.status, result.error) });
      return;
    }
    adopt(result.data, success);
  }

  function handleRestore() {
    return runRestore(
      restoreVoiceDefaultContentVoiceRestoreDefaultPost(),
      "Voice restored to the built-in default.",
    );
  }

  /** The admin picked an earlier version in the history table. */
  function handleRestoreVersion(versionNumber: number) {
    return runRestore(
      restoreVoiceVersionContentVoiceVersionsVersionNumberRestorePost({
        path: { version_number: versionNumber },
      }),
      `Voice restored to v${versionNumber}.`,
    );
  }

  if (!isAdmin) {
    return (
      <div className="card settings-form">
        <dl className="read-only">
          {VOICE_FIELDS.map((field) => (
            <div key={field.name}>
              <dt>{field.label}</dt>
              <dd>{saved[field.name] || <span className="empty-value">Not set</span>}</dd>
            </div>
          ))}
          <div>
            <dt>Banned words and phrases</dt>
            <dd>
              {saved.banned_words.length > 0 ? (
                saved.banned_words.map((word) => (
                  <span className="badge" key={word}>
                    {word}
                  </span>
                ))
              ) : (
                <span className="empty-value">Not set</span>
              )}
            </dd>
          </div>
        </dl>
        {/* History sits in the card's footer row, same as the admin form. */}
        <div className="card-footer card-footer-end">
          <VersionHistory
            load={() => getVoiceVersionsContentVoiceVersionsGet()}
            refreshKey={historyKey}
            inline
          />
        </div>
      </div>
    );
  }

  return (
    <form
      className="card settings-form"
      onSubmit={(event) => void handleSave(event)}
      aria-label="Edit voice"
    >
      <AiAssistBar ai={ai} />
      <div className="settings-grid">
      {VOICE_FIELDS.map((field) => (
        // The two long texts get a taller box (T-208); Tone and Banned words keep the short one.
        <label
          className={`field ${TALL_FIELDS.has(field.name) ? "field-tall" : ""} ${aiTargetClass(ai, field.name)}`}
          key={field.name}
        >
          <span className="field-label-row">
            {field.label}
            {aiTargetClass(ai, field.name) && <span className="ai-target-badge">AI will update</span>}
          </span>
          <textarea
            rows={TALL_FIELDS.has(field.name) ? 6 : 2}
            value={draft[field.name]}
            onChange={(event) => setDraft({ ...draft, [field.name]: event.target.value })}
          />
        </label>
      ))}
      <label className={`field ${aiTargetClass(ai, BANNED_FIELD.name)}`}>
        <span className="field-label-row">
          {BANNED_FIELD.label} (one per line)
          {aiTargetClass(ai, BANNED_FIELD.name) && (
            <span className="ai-target-badge">AI will update</span>
          )}
        </span>
        <textarea rows={2} value={bannedText} onChange={(event) => setBannedText(event.target.value)} />
      </label>
      </div>
      <Notice message={notice} />
      {/* One footer row: Save and Restore on the left, history on the right. */}
      <div className="card-footer">
        <button className="button" type="submit" disabled={busy || !hasChanges}>
          Save voice
        </button>
        <RestoreDefaultButton label="Restore default voice" busy={busy} onConfirm={() => void handleRestore()} />
        <VersionHistory
          load={() => getVoiceVersionsContentVoiceVersionsGet()}
          refreshKey={historyKey}
          inline
          busy={busy}
          onRestore={(versionNumber) => void handleRestoreVersion(versionNumber)}
        />
      </div>
    </form>
  );
}

/** Renders the voice (editable for admins), the link to the profiles and the change history. */
export default function VoiceScreen() {
  const isAdmin = useCurrentUser().role === "admin";
  const { data, error, loading, reload } = useLoad(() => getVoiceContentVoiceGet());
  // Changes whenever the voice is saved or restored, so the open history reloads.
  const [historyKey, setHistoryKey] = useState("0");

  return (
    <section>
      <h1>Voice and profiles</h1>
      <p>
        The voice is how Alphaleo sounds in every email the AI writes.{" "}
        {isAdmin ? "You can edit it here." : "Only an admin can change it."} Segment guidance is on
        the segment profiles below; the email layouts are on the{" "}
        <Link href="/content/structures">Email Structures tab</Link>.
      </p>
      {loading && <p aria-live="polite">Loading…</p>}
      {error && (
        <p className="notice notice-error" role="alert">
          {error}{" "}
          <button className="button button-secondary" type="button" onClick={reload}>
            Try again
          </button>
        </p>
      )}
      {data && (
        <VoiceBody
          voice={data}
          isAdmin={isAdmin}
          onChanged={() => setHistoryKey((key) => String(Number(key) + 1))}
          historyKey={historyKey}
        />
      )}
    </section>
  );
}
