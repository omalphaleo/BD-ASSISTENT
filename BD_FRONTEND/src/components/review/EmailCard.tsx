"use client";

/**
 * One email of a sequence on the review screen (collapsible accordion + scoped AI editor).
 *
 * Renders collapsed by default with a summary header (step, lead name, subject, status & check
 * indicators). Expanding reveals the plain-text email preview, aligned validation checks,
 * per-field edit form, and an isolated AI assistant scoped strictly to this email and its fields.
 */
import { useRef, useState, type ReactNode } from "react";

import EmailAiChat, {
  type AssistCall,
  type EmailChatState,
} from "@/components/review/EmailAiChat";
import HighlightedText, {
  HighlightedTextarea,
} from "@/components/review/HighlightedText";
import ProofPointSource from "@/components/review/ProofPointSource";
import RecipientPreviewDialog from "@/components/review/RecipientPreviewDialog";
import type { EmailDetail, UsedKnowledgeItem, ValidatorCheck } from "@/lib/review/api";
import {
  checkNumber,
  hasSpans,
  segmentsByOffsets,
  segmentsBySearch,
  type EditorTexts,
} from "@/lib/review/highlights";
import {
  changedSections,
  checkLabel,
  resultLabel,
  sectionLabel,
  statusBadgeClass,
  summarizeChecks,
} from "@/lib/review/review";
import Button from "@/components/ui/Button";

const STEP_TITLES: Record<number, string> = {
  1: "First email",
  2: "Follow-up 1",
  3: "Follow-up 2",
};

/** Names of the AI sections with the subject first, then the rest in the server's order. */
function sectionNames(sections: Readonly<Record<string, string>>): string[] {
  const names = Object.keys(sections);
  return [
    ...names.filter((n) => n === "subject"),
    ...names.filter((n) => n !== "subject"),
  ];
}

/** Restarts the pulse animation on an element (removing and re-adding the class). */
function pulse(element: HTMLElement): void {
  element.classList.remove("hl-pulse");
  void element.offsetWidth; // forces a reflow so the animation restarts on a repeat click
  element.classList.add("hl-pulse");
}

/** Renders one collapsible email item with preview, checks, edit form and scoped AI chat. */
export default function EmailCard({
  sequenceId,
  assist,
  note,
  beforeSave,
  usedKnowledge,
  email,
  leadName,
  expanded,
  canEdit,
  busy,
  chatState,
  onToggle,
  onSave,
  onIgnoreCheck,
  onUpdateChat,
}: Readonly<{
  /** Needed only by the review screen's AI call; the monitor passes `assist` instead. */
  sequenceId?: string;
  assist?: AssistCall;
  /** A line shown above the preview (for example when an email was sent). */
  note?: string;
  /**
   * Extra content rendered inside the edit form, right above the Save button; it receives
   * whether the rep has unsaved edits. The monitor uses it for the mandatory reason (T-253).
   */
  beforeSave?: (hasChanges: boolean) => ReactNode;
  /**
   * The knowledge items the draft used (T-622). Pass it (even empty) to show the read-only
   * "Proof point source" block under the first email; omit it (the monitor) to hide the block.
   */
  usedKnowledge?: readonly UsedKnowledgeItem[];
  email: EmailDetail;
  leadName: string;
  expanded: boolean;
  canEdit: boolean;
  busy: boolean;
  chatState: EmailChatState;
  onToggle: () => void;
  onSave: (step: number, sections: Record<string, string>) => Promise<boolean>;
  /** Ignore or restore one failed check (T-347); omit to hide the buttons (the monitor does). */
  onIgnoreCheck?: (
    step: number,
    check: ValidatorCheck,
    ignored: boolean,
  ) => Promise<boolean>;
  onUpdateChat: (updater: (prev: EmailChatState) => EmailChatState) => void;
}>) {
  const [serverSnapshot, setServerSnapshot] = useState(() =>
    JSON.stringify(email.ai_sections),
  );
  const [edited, setEdited] = useState<Record<string, string>>({
    ...email.ai_sections,
  });

  const latestSnapshot = JSON.stringify(email.ai_sections);
  if (latestSnapshot !== serverSnapshot) {
    setServerSnapshot(latestSnapshot);
    setEdited({ ...email.ai_sections });
  }

  const cardRef = useRef<HTMLElement>(null);
  const [activeCheck, setActiveCheck] = useState<string | null>(null);
  // The "Preview as recipient" dialog is mounted only while open, so each open fetches again.
  const [previewOpen, setPreviewOpen] = useState(false);

  const stepTitle = STEP_TITLES[email.step] ?? `Email ${email.step}`;
  const changes = changedSections(email.ai_sections, edited);
  const hasChanges = Object.keys(changes).length > 0;
  // Highlights follow the rep's unsaved edits: flagged text that was edited away is cleared
  // here at once, and the server's re-check on Save then confirms it (T-343).
  const editorTexts: EditorTexts | undefined = hasChanges
    ? {
        saved: [email.subject ?? "", ...Object.values(email.ai_sections)],
        editing: Object.values(edited),
      }
    : undefined;

  /** Checks panel click: scroll to the check's highlights in the preview and pulse them. */
  const jumpToHighlights = (check: string) => {
    setActiveCheck(check);
    const marks = cardRef.current?.querySelectorAll<HTMLElement>(
      `.review-preview-box [data-hl-check="${check}"]`,
    );
    if (!marks || marks.length === 0) return;
    marks[0].scrollIntoView({ behavior: "smooth", block: "center" });
    marks.forEach(pulse);
  };

  /** Highlight click: bring the matching row of the Checks panel into view and pulse it. */
  const jumpToCheckRow = (check: string) => {
    setActiveCheck(check);
    const row = cardRef.current?.querySelector<HTMLElement>(
      `[data-check-row="${check}"]`,
    );
    if (!row) return;
    row.scrollIntoView({ behavior: "smooth", block: "nearest" });
    pulse(row);
  };
  const names = sectionNames(email.ai_sections);
  const checksSummary = summarizeChecks(email.checks);
  const subjectText = email.subject ?? "Same thread as first email";

  return (
    <article
      ref={cardRef}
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
          <div
            className="review-row-top"
            data-testid={`email-row-top-${email.step}`}
          >
            <div className="review-preview-box">
              {email.subject && (
                <p className="review-preview-subject">
                  <span className="review-preview-label">Subject:</span>{" "}
                  <HighlightedText
                    segments={segmentsByOffsets(
                      email.subject,
                      "subject",
                      email.checks,
                      editorTexts,
                    )}
                    onSelect={jumpToCheckRow}
                  />
                </p>
              )}
              {/* Plain text on purpose: React escapes it, so email text can never run as HTML. */}
              <pre className="email-preview review-email-preview">
                <HighlightedText
                  segments={segmentsByOffsets(
                    email.body,
                    "body",
                    email.checks,
                    editorTexts,
                  )}
                  onSelect={jumpToCheckRow}
                />
              </pre>
              {/* T-528: the review page only (the monitor passes no sequence id). */}
              {sequenceId && (
                <div className="row-actions">
                  <Button onClick={() => setPreviewOpen(true)}>Preview as recipient</Button>
                </div>
              )}
              {email.step === 1 && usedKnowledge !== undefined && (
                <ProofPointSource items={usedKnowledge} />
              )}
            </div>

            <section
              className="review-checks-panel"
              aria-label={`Checks panel for ${stepTitle}`}
            >
              <div className="review-checks-head">
                <h4>Checks</h4>
                <span className="review-checks-summary">{checksSummary}</span>
              </div>
              <ul
                className="review-checks-list"
                aria-label={`Checks for ${stepTitle}`}
              >
                {email.checks.map((check) => (
                  <li
                    key={check.check}
                    className={`review-check-row${
                      hasSpans(check) ? " review-check-row-linked" : ""
                    }${activeCheck === check.check ? " review-check-row-active" : ""}`}
                    data-check-row={check.check}
                    {...(hasSpans(check)
                      ? {
                          role: "button",
                          tabIndex: 0,
                          title: `Show where check #${checkNumber(check.check)} flagged the text`,
                          onClick: () => jumpToHighlights(check.check),
                          onKeyDown: (event: React.KeyboardEvent) => {
                            if (event.key === "Enter" || event.key === " ") {
                              event.preventDefault();
                              jumpToHighlights(check.check);
                            }
                          },
                        }
                      : {})}
                  >
                    <span
                      className={
                        check.ignored
                          ? "badge badge-muted"
                          : statusBadgeClass(check.status)
                      }
                    >
                      {check.ignored ? "Ignored" : resultLabel(check.status)}
                    </span>
                    <div className="review-check-body">
                      <span className="review-check-name">
                        {checkLabel(check.check)}
                      </span>
                      {check.message && (
                        <span className="review-check-message">
                          {check.message}
                        </span>
                      )}
                    </div>
                    {canEdit &&
                      onIgnoreCheck &&
                      (check.can_ignore || check.ignored) && (
                        <button
                          type="button"
                          className="button button-secondary review-check-ignore"
                          disabled={busy}
                          aria-label={`${check.ignored ? "Restore" : "Ignore"} check #${checkNumber(check.check)} for ${stepTitle}`}
                          onClick={(event) => {
                            event.stopPropagation(); // do not trigger the row's highlight jump
                            void onIgnoreCheck(
                              email.step,
                              check.check,
                              !check.ignored,
                            );
                          }}
                        >
                          {check.ignored ? "Undo" : "Ignore"}
                        </button>
                      )}
                  </li>
                ))}
                {email.checks.length === 0 && (
                  <li className="review-check-empty">No check results yet.</li>
                )}
              </ul>
            </section>
          </div>

          {canEdit && names.length > 0 && (
            <div
              className="review-row-bottom"
              data-testid={`email-row-bottom-${email.step}`}
            >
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
                  The greeting, call to action and signature are fixed and
                  cannot be edited.
                </p>
                {names.map((name) => {
                  const isAiTarget =
                    chatState.targetField === "all" ||
                    chatState.targetField === name;
                  return (
                    <label
                      className={`field${isAiTarget ? " review-field-targeted" : ""}`}
                      key={name}
                    >
                      <span className="field-label-row">
                        <span>{sectionLabel(name)}</span>
                        {isAiTarget && (
                          <span className="review-target-tag">AI scope</span>
                        )}
                      </span>
                      <HighlightedTextarea
                        rows={name === "subject" ? 1 : 3}
                        value={edited[name] ?? ""}
                        segments={segmentsBySearch(
                          edited[name] ?? "",
                          name === "subject" ? "subject" : "body",
                          email.checks,
                        )}
                        onChange={(value) => {
                          setEdited((current) => ({
                            ...current,
                            [name]: value,
                          }));
                        }}
                      />
                    </label>
                  );
                })}
                {beforeSave?.(hasChanges)}
                <div className="row-actions">
                  <Button variant="primary"
                    type="submit"
                    disabled={busy || !hasChanges}
                  >
                    Save changes
                  </Button>
                  {hasChanges && (
                    <Button
                      disabled={busy}
                      onClick={() => setEdited({ ...email.ai_sections })}
                    >
                      Discard edits
                    </Button>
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
      {previewOpen && sequenceId && (
        <RecipientPreviewDialog
          sequenceId={sequenceId}
          step={email.step}
          onClose={() => setPreviewOpen(false)}
        />
      )}
    </article>
  );
}
