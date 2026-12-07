"use client";

/**
 * One email of a sequence on the review screen (collapsible accordion + scoped AI editor).
 *
 * Renders collapsed by default with a summary header (step, lead name, subject, status & check
 * indicators). Expanding reveals the plain-text email preview, aligned validation checks,
 * per-field edit form, and an isolated AI assistant scoped strictly to this email and its fields.
 */
import { useState } from "react";

import EmailAiChat, { type AssistCall, type EmailChatState } from "@/components/review/EmailAiChat";
import type { EmailDetail } from "@/lib/review/api";
import {
  changedSections,
  checkLabel,
  resultLabel,
  sectionLabel,
  statusBadgeClass,
  summarizeChecks,
} from "@/lib/review/review";

const STEP_TITLES: Record<number, string> = {
  1: "First email",
  2: "Follow-up 1",
  3: "Follow-up 2",
};

/** Names of the AI sections with the subject first, then the rest in the server's order. */
function sectionNames(sections: Readonly<Record<string, string>>): string[] {
  const names = Object.keys(sections);
  return [...names.filter((n) => n === "subject"), ...names.filter((n) => n !== "subject")];
}

/** Renders one collapsible email item with preview, checks, edit form and scoped AI chat. */
export default function EmailCard({
  sequenceId,
  assist,
  note,
  email,
  leadName,
  expanded,
  canEdit,
  busy,
  chatState,
  onToggle,
  onSave,
  onUpdateChat,
}: Readonly<{
  /** Needed only by the review screen's AI call; the monitor passes `assist` instead. */
  sequenceId?: string;
  assist?: AssistCall;
  /** A line shown above the preview (for example when an email was sent). */
  note?: string;
  email: EmailDetail;
  leadName: string;
  expanded: boolean;
  canEdit: boolean;
  busy: boolean;
  chatState: EmailChatState;
  onToggle: () => void;
  onSave: (step: number, sections: Record<string, string>) => Promise<boolean>;
  onUpdateChat: (updater: (prev: EmailChatState) => EmailChatState) => void;
}>) {
  const [serverSnapshot, setServerSnapshot] = useState(() => JSON.stringify(email.ai_sections));
  const [edited, setEdited] = useState<Record<string, string>>({ ...email.ai_sections });

  const latestSnapshot = JSON.stringify(email.ai_sections);
  if (latestSnapshot !== serverSnapshot) {
    setServerSnapshot(latestSnapshot);
    setEdited({ ...email.ai_sections });
  }

  const stepTitle = STEP_TITLES[email.step] ?? `Email ${email.step}`;
  const changes = changedSections(email.ai_sections, edited);
  const hasChanges = Object.keys(changes).length > 0;
  const names = sectionNames(email.ai_sections);
  const checksSummary = summarizeChecks(email.checks);
  const subjectText = email.subject ?? "Same thread as first email";

  return (
    <article
      className={`card review-email-card${expanded ? " review-email-card-open" : ""}`}
      aria-label={stepTitle}
    >
      <button
        type="button"
        className="review-accordion-trigger"
        aria-expanded={expanded}
        onClick={onToggle}
      >
        <div className="review-accordion-summary">
          <div className="review-accordion-topline">
            <h3 className="review-accordion-title">{stepTitle}</h3>
            <span className="review-accordion-recipient">To {leadName}</span>
            {email.has_history && <span className="badge">Edited</span>}
            {hasChanges && <span className="badge badge-warn">Unsaved</span>}
          </div>
          <p className="review-accordion-subject">{subjectText}</p>
        </div>
        <div className="review-accordion-indicators">
          <span className="review-checks-summary">{checksSummary}</span>
          <span className={statusBadgeClass(email.validation_status)}>
            {resultLabel(email.validation_status)}
          </span>
          <span className="review-accordion-chevron" aria-hidden="true">
            {expanded ? "▾" : "▸"}
          </span>
        </div>
      </button>

      {expanded && (
        <div className="review-accordion-body">
          {note && <p className="monitor-muted">{note}</p>}
          <div className="review-row-top" data-testid={`email-row-top-${email.step}`}>
            <div className="review-preview-box">
              {email.subject && (
                <p className="review-preview-subject">
                  <span className="review-preview-label">Subject:</span> {email.subject}
                </p>
              )}
              {/* Plain text on purpose: React escapes it, so email text can never run as HTML. */}
              <pre className="email-preview review-email-preview">{email.body}</pre>
            </div>

            <section className="review-checks-panel" aria-label={`Checks panel for ${stepTitle}`}>
              <div className="review-checks-head">
                <h4>Checks</h4>
                <span className="review-checks-summary">{checksSummary}</span>
              </div>
              <ul
                className="review-checks-list"
                aria-label={`Checks for ${stepTitle}`}
              >
                {email.checks.map((check) => (
                  <li key={check.check} className="review-check-row">
                    <span className={statusBadgeClass(check.status)}>
                      {resultLabel(check.status)}
                    </span>
                    <div className="review-check-body">
                      <span className="review-check-name">{checkLabel(check.check)}</span>
                      {check.message && (
                        <span className="review-check-message">{check.message}</span>
                      )}
                    </div>
                  </li>
                ))}
                {email.checks.length === 0 && (
                  <li className="review-check-empty">No check results yet.</li>
                )}
              </ul>
            </section>
          </div>

          {canEdit && names.length > 0 && (
            <div className="review-row-bottom" data-testid={`email-row-bottom-${email.step}`}>
              <form
                className="review-edit-form"
                aria-label={`Edit ${stepTitle}`}
                onSubmit={(event) => {
                  event.preventDefault();
                  void onSave(email.step, changes);
                }}
              >
                <h4>Edit the AI-written parts</h4>
                <p className="hint">
                  The greeting, call to action and signature are fixed and cannot be edited.
                </p>
                {names.map((name) => {
                  const isAiTarget =
                    chatState.targetField === "all" || chatState.targetField === name;
                  return (
                    <label
                      className={`field${isAiTarget ? " review-field-targeted" : ""}`}
                      key={name}
                    >
                      <span className="field-label-row">
                        <span>{sectionLabel(name)}</span>
                        {isAiTarget && <span className="review-target-tag">AI scope</span>}
                      </span>
                      <textarea
                        rows={name === "subject" ? 1 : 3}
                        value={edited[name] ?? ""}
                        onChange={(e) => {
                          const value = e.target.value;
                          setEdited((current) => ({ ...current, [name]: value }));
                        }}
                      />
                    </label>
                  );
                })}
                <div className="row-actions">
                  <button className="button" type="submit" disabled={busy || !hasChanges}>
                    Save changes
                  </button>
                  {hasChanges && (
                    <button
                      className="button button-secondary"
                      type="button"
                      disabled={busy}
                      onClick={() => setEdited({ ...email.ai_sections })}
                    >
                      Discard edits
                    </button>
                  )}
                </div>
              </form>

              <EmailAiChat
                sequenceId={sequenceId}
                assist={assist}
                step={email.step}
                stepTitle={stepTitle}
                sectionNames={names}
                currentSections={edited}
                chatState={chatState}
                disabled={busy}
                onUpdateChat={onUpdateChat}
                onApplySections={(suggested) =>
                  setEdited((current) => ({ ...current, ...suggested }))
                }
                onUndoSections={(previous) =>
                  setEdited((current) => ({ ...current, ...previous }))
                }
              />
            </div>
          )}
        </div>
      )}
    </article>
  );
}
