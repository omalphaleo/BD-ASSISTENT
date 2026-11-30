"use client";

/**
 * One email of a sequence on the review screen (task M4-B5).
 *
 * Needed so the rep sees the email exactly as the server composed it (a plain-text preview: the
 * fixed parts, such as the greeting and signature, are inside it and cannot be changed), the
 * nine automatic check results, and a form with only the AI-written sections to edit. Saving
 * sends the changed AI sections only; the server rebuilds the text, runs the checks again and
 * answers with the new email. The email text is rendered as text, never as HTML. Holds no rule.
 */
import { useState } from "react";

import {
  changedSections,
  checkLabel,
  resultLabel,
  sectionLabel,
} from "@/lib/review/review";
import type { EmailDetail } from "@/lib/review/api";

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

/** Renders one email: preview, checks and (for the owner of an open sequence) the edit form. */
export default function EmailCard({
  email,
  canEdit,
  busy,
  onSave,
}: Readonly<{
  email: EmailDetail;
  canEdit: boolean;
  busy: boolean;
  onSave: (step: number, sections: Record<string, string>) => Promise<boolean>;
}>) {
  const [edited, setEdited] = useState<Record<string, string>>({ ...email.ai_sections });
  const changes = changedSections(email.ai_sections, edited);
  const hasChanges = Object.keys(changes).length > 0;
  const names = sectionNames(email.ai_sections);

  return (
    <article className="card" aria-label={STEP_TITLES[email.step] ?? `Email ${email.step}`}>
      <h3>
        {STEP_TITLES[email.step] ?? `Email ${email.step}`}{" "}
        <span className={`badge badge-${email.validation_status}`}>
          {resultLabel(email.validation_status)}
        </span>
        {email.has_history && <span className="badge"> Edited or regenerated</span>}
      </h3>
      {email.subject && (
        <p>
          <strong>Subject:</strong> {email.subject}
        </p>
      )}
      {/* Plain text on purpose: React escapes it, so email text can never run as HTML. */}
      <pre
        className="email-preview"
        style={{ whiteSpace: "pre-wrap", fontFamily: "inherit", margin: "0 0 1rem" }}
      >
        {email.body}
      </pre>

      <h4>Checks</h4>
      <ul aria-label={`Checks for ${STEP_TITLES[email.step] ?? "this email"}`}>
        {email.checks.map((check) => (
          <li key={check.check}>
            <span className={`badge badge-${check.status}`}>{resultLabel(check.status)}</span>{" "}
            {checkLabel(check.check)}
            {check.message && <> — {check.message}</>}
          </li>
        ))}
        {email.checks.length === 0 && <li>No check results yet.</li>}
      </ul>

      {canEdit && names.length > 0 && (
        <form
          aria-label={`Edit ${STEP_TITLES[email.step] ?? "email"}`}
          onSubmit={(event) => {
            event.preventDefault();
            void onSave(email.step, changes);
          }}
        >
          <h4>Edit the AI-written parts</h4>
          <p className="hint">
            The greeting, call to action and signature are fixed and cannot be edited.
          </p>
          {names.map((name) => (
            <label className="field" key={name}>
              <span>{sectionLabel(name)}</span>
              <textarea
                rows={name === "subject" ? 1 : 3}
                value={edited[name] ?? ""}
                onChange={(e) => setEdited((current) => ({ ...current, [name]: e.target.value }))}
              />
            </label>
          ))}
          <button className="button" type="submit" disabled={busy || !hasChanges}>
            Save changes
          </button>
        </form>
      )}
    </article>
  );
}
