"use client";

/**
 * The review screen of one lead's three-email sequence (task M4-B5).
 *
 * Needed so the rep can read the three emails with their check results and the writing guidance
 * that applied (D-113), edit the AI-written parts, regenerate, approve, reject and undo an
 * approval. Managers and admins see the same page read-only (no buttons; the server refuses
 * their changes anyway). Every action calls the server and shows its answer: the server decides
 * whether a failed check blocks approval, what the final text is and who may act (D-086, D-091).
 */
import Link from "next/link";
import { useState } from "react";

import EmailCard from "@/components/review/EmailCard";
import { useCurrentUser } from "@/lib/auth-context";
import {
  approveSequenceSequencesSequenceIdApprovePost,
  editEmailSequencesSequenceIdEmailsStepPatch,
  regenerateSequenceSequencesSequenceIdRegeneratePost,
  rejectSequenceSequencesSequenceIdRejectPost,
  undoApprovalSequencesSequenceIdUndoApprovalPost,
  type SequenceDetail,
} from "@/lib/review/api";
import { describeReviewFailure, statusLabel } from "@/lib/review/review";
import { useSequence } from "@/lib/review/use-review";

type Answer = Readonly<{
  data?: SequenceDetail;
  error?: unknown;
  response?: { status: number };
}>;

/** Renders one sequence for review, for the id in the address. */
export default function SequenceReview({ sequenceId }: Readonly<{ sequenceId: string }>) {
  const isRep = useCurrentUser().role === "rep";
  const { detail, error, loading, setDetail, reload } = useSequence(sequenceId);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ kind: "info" | "error"; text: string } | null>(null);
  const [feedback, setFeedback] = useState("");

  /** Runs one action, shows the server's refusal or the new state of the sequence. */
  async function act(call: () => Promise<Answer>, doneText: string): Promise<boolean> {
    setBusy(true);
    setNotice(null);
    try {
      const result = await call();
      if (result.data) {
        setDetail(result.data);
        setNotice({ kind: "info", text: doneText });
        setBusy(false);
        return true;
      }
      setNotice({ kind: "error", text: describeReviewFailure(result.response?.status, result.error) });
      reload(); // a refused approval still stored fresh check results: show them
    } catch {
      setNotice({ kind: "error", text: describeReviewFailure(undefined) });
    }
    setBusy(false);
    return false;
  }

  if (loading) return <p aria-live="polite">Loading…</p>;
  if (!detail) {
    return (
      <p className="notice notice-error" role="alert">
        {error ?? describeReviewFailure(404)}
      </p>
    );
  }

  const { summary, emails, guidance } = detail;
  const open = summary.status === "ready" || summary.status === "needs_attention";
  const anyFailed = emails.some((email) => email.validation_status === "failed");
  const canApprove = isRep && summary.status === "ready" && !anyFailed;
  const path = { sequence_id: sequenceId };

  return (
    <section>
      <h1>{summary.lead_name}</h1>
      <p>
        {[summary.lead_title, summary.company_name].filter(Boolean).join(" · ")}
        {" · "}Campaign: <Link href={`/campaigns/${summary.campaign_id}`}>{summary.campaign_name}</Link>
      </p>
      <p>
        Status: <span className="badge">{statusLabel(summary.status)}</span>
      </p>

      {summary.status === "generating" && (
        <p className="notice notice-info" role="status">
          The emails are being written. This page refreshes by itself.
        </p>
      )}
      {summary.status === "needs_attention" && (
        <p className="notice notice-error" role="status">
          A check failed twice. Edit the emails so every check passes, or regenerate them.
        </p>
      )}
      {notice && (
        <p
          className={`notice notice-${notice.kind}`}
          role={notice.kind === "error" ? "alert" : "status"}
        >
          {notice.text}
        </p>
      )}

      <section aria-label="Writing guidance">
        <h2>Writing guidance applied</h2>
        {guidance ? (
          <ul>
            <li>Voice: {guidance.voice_tone ?? "none"}</li>
            <li>Company size: {guidance.size_profile ?? "none"}</li>
            <li>Industry: {guidance.industry_profile ?? "none"}</li>
          </ul>
        ) : (
          <p>No guidance is recorded for this sequence.</p>
        )}
      </section>

      {emails.length === 0 && <p>No emails were written for this lead yet.</p>}
      {emails.map((email) => (
        <EmailCard
          // Remount after a save or a regenerate so the form shows the server's text.
          key={`${email.step}:${JSON.stringify(email.ai_sections)}`}
          email={email}
          canEdit={isRep && open}
          busy={busy}
          onSave={(step, sections) =>
            act(
              () =>
                editEmailSequencesSequenceIdEmailsStepPatch({
                  path: { ...path, step },
                  body: { ai_sections: sections },
                }),
              "Saved. The checks ran again.",
            )
          }
        />
      ))}

      {isRep && (
        <div className="row-actions">
          {open && (
            <button
              className="button"
              type="button"
              disabled={busy || !canApprove}
              title={
                anyFailed ? "A failed check blocks approval" : undefined
              }
              onClick={() =>
                void act(
                  () => approveSequenceSequencesSequenceIdApprovePost({ path }),
                  "Approved.",
                )
              }
            >
              Approve
            </button>
          )}
          {open && (
            <button
              className="button button-secondary"
              type="button"
              disabled={busy}
              onClick={() =>
                void act(
                  () => rejectSequenceSequencesSequenceIdRejectPost({ path }),
                  "Rejected.",
                )
              }
            >
              Reject
            </button>
          )}
          {summary.status === "approved" && (
            <button
              className="button button-secondary"
              type="button"
              disabled={busy}
              onClick={() =>
                void act(
                  () => undoApprovalSequencesSequenceIdUndoApprovalPost({ path }),
                  "Approval undone.",
                )
              }
            >
              Undo approval
            </button>
          )}
        </div>
      )}

      {isRep && open && (
        <form
          aria-label="Regenerate"
          onSubmit={(event) => {
            event.preventDefault();
            void act(
              () =>
                regenerateSequenceSequencesSequenceIdRegeneratePost({
                  path,
                  body: { feedback: feedback.trim() === "" ? null : feedback.trim() },
                }),
              "Writing the emails again. This page refreshes by itself.",
            ).then((ok) => ok && setFeedback(""));
          }}
        >
          <h2>Write them again</h2>
          <label className="field">
            <span>Guidance for the rewrite (optional)</span>
            <input
              type="text"
              value={feedback}
              maxLength={500}
              onChange={(e) => setFeedback(e.target.value)}
            />
          </label>
          <button className="button button-secondary" type="submit" disabled={busy}>
            Regenerate
          </button>
        </form>
      )}

      <p>
        <Link href={`/review?campaign=${summary.campaign_id}`}>Back to the review queue</Link>
      </p>
    </section>
  );
}
