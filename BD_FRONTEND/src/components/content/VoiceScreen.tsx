"use client";

/**
 * The Voice screen: the global writing voice and its banned words (task M4-A5, D-085, D-113).
 *
 * Needed so every BD user can read the voice the AI writes in, and so an admin can edit it,
 * restore the built-in default and read the change history (D-112). Admins get the form; every
 * other role gets a read-only view. AI-generated fields remain outlined after generation so the
 * admin can see what changed. The server enforces who may save or restore.
 */
import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";

import EditableField from "@/components/content/EditableField";
import FieldAiAssist from "@/components/content/FieldAiAssist";
import Notice, { type NoticeMessage } from "@/components/content/Notice";
import RestoreDefaultButton from "@/components/content/RestoreDefaultButton";
import SettingsTabs from "@/components/content/SettingsTabs";
import PageHeader from "@/components/ui/PageHeader";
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

/** The voice editor highlights AI-changed boxes; everyone else sees read-only text. */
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
  const formRef = useRef<HTMLFormElement>(null);

  // T-245: the boxes show all their text. `field-sizing: content` (CSS) does it where supported;
  // elsewhere set each box's height from its scrollHeight on mount, on a change and on resize.
  useEffect(() => {
    if (typeof CSS !== "undefined" && CSS.supports("field-sizing", "content")) return;
    function fit() {
      formRef.current?.querySelectorAll("textarea").forEach((box) => {
        box.style.height = "auto";
        box.style.height = `${box.scrollHeight}px`;
      });
    }
    fit();
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, [draft, bannedText]);

  const current: VoiceDraft = { ...draft, banned_words: parseBannedWords(bannedText) };
  const changes = changedFields(toDraft(saved), current);
  // Current text of every box by API field name (banned words as the one-per-line text).
  const texts: Record<string, string> = { ...draft, banned_words: bannedText };

  /** The other boxes' text, as background so the AI's text for one box fits the rest (T-248). */
  function contextFor(name: string): Record<string, string> {
    const entries = VOICE_ASSIST_FIELDS.filter((f) => f.name !== name && texts[f.name].trim() !== "");
    return Object.fromEntries(entries.map((f) => [f.label, texts[f.name].slice(0, 1500)]));
  }

  function adopt(result: VoiceResponse, text: string) {
    setSaved(result);
    setDraft(toDraft(result));
    setBannedText(formatBannedWords(result.banned_words));
    setNotice({ kind: "success", text });
    onChanged();
  }

  /**
   * Saves one field only (T-248, T-252); resolves true on success so the box leaves edit mode. Other boxes keep their unsaved edits: only this box's draft is
   * reset from the server's answer, and the history reloads through onChanged.
   */
  async function handleSaveField(name: keyof VoiceDraft, label: string): Promise<boolean> {
    setBusy(true);
    setNotice(null);
    const result = await updateVoiceContentVoicePatch({
      body: { [name]: current[name] } as VoiceUpdate,
    });
    setBusy(false);
    if (!result.data) {
      setNotice({ kind: "error", text: describeContentFailure(result.response?.status, result.error) });
      return false;
    }
    const answer = result.data;
    setSaved(answer);
    if (name === "banned_words") setBannedText(formatBannedWords(answer.banned_words));
    else setDraft((existing) => ({ ...existing, [name]: answer[name] }));
    setNotice({ kind: "success", text: `${label} saved.` });
    onChanged();
    return true;
  }

  /** Cancel on one box: back to its last saved text. */
  function revertField(name: keyof VoiceDraft) {
    if (name === "banned_words") setBannedText(formatBannedWords(saved.banned_words));
    else setDraft((existing) => ({ ...existing, [name]: saved[name] }));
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
      ref={formRef}
      className="card settings-form"
      onSubmit={(event: FormEvent) => event.preventDefault()}
      aria-label="Edit voice"
    >
      <div className="settings-grid settings-grid-single">
        {VOICE_ASSIST_FIELDS.map((field) => {
          const name = field.name as keyof VoiceDraft;
          const isBanned = name === "banned_words";
          return (
            <FieldAiAssist
              key={name}
              section="voice"
              field={field}
              values={{ [name]: texts[name] }}
              context={contextFor(name)}
              onApply={(text) => (isBanned ? setBannedText(text) : setDraft({ ...draft, [name]: text }))}
            >
              {(aiChanged, aiAction) => (
                // The two long texts get a taller box (T-208); Tone and Banned words keep the short one.
                <EditableField
                  label={isBanned ? `${field.label} (one per line)` : field.label}
                  value={texts[name]}
                  rows={TALL_FIELDS.has(name) ? 6 : 2}
                  className={`${TALL_FIELDS.has(name) ? "field-tall" : ""} ${aiChanged ? "field-ai-changed" : ""}`}
                  beforeEdit={aiAction}
                  dirty={name in changes}
                  busy={busy}
                  onChange={(text) => (isBanned ? setBannedText(text) : setDraft({ ...draft, [name]: text }))}
                  onRevert={() => revertField(name)}
                  onSave={() => handleSaveField(name, field.label)}
                />
              )}
            </FieldAiAssist>
          );
        })}
      </div>
      <Notice message={notice} />
      {/* Footer row: Restore on the left, history on the right. Each field has its own Save. */}
      <div className="card-footer">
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
      {/* Tab bar first, then the header: same order as the Configuration pages. */}
      <SettingsTabs active="voice" />
      <p> </p>
      <PageHeader
        title="Email Voice"
        description={
          <>
            The voice is how Alphaleo sounds in every email the AI writes.{" "}
            {isAdmin ? "You can edit it here." : "Only an admin can change it."} Segment guidance is
            on the segment profiles below; the email layouts are on the{" "}
            <Link href="/content/structures">Email structures tab</Link>.
          </>
        }
      />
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
