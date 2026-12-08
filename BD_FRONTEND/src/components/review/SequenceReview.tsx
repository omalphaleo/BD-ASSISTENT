"use client";

/**
 * The review screen of one lead's three-email sequence (task M4-B5, refactored for accordion + AI).
 *
 * Needed so the rep can inspect each email in a collapsible accordion, refine individual emails
 * or fields with an isolated per-email AI assistant, save edits, regenerate, approve, reject, and
 * undo an approval. Admins edit and use the AI assistant like the rep (T-206); managers see the
 * page read-only. Every action calls the server and shows its answer.
 */
import Link from "next/link";
import { useState } from "react";

import {
  createInitialEmailChatState,
  type EmailChatState,
} from "@/components/review/EmailAiChat";
import EmailCard from "@/components/review/EmailCard";
import { useCurrentUser } from "@/lib/auth-context";
import {
  approveSequenceSequencesSequenceIdApprovePost,
  editEmailSequencesSequenceIdEmailsStepPatch,
  rejectSequenceSequencesSequenceIdRejectPost,
  setCheckIgnoredSequencesSequenceIdEmailsStepChecksCheckIgnorePut,
  undoApprovalSequencesSequenceIdUndoApprovalPost,
  undoRejectionSequencesSequenceIdUndoRejectionPost,
  type SequenceDetail,
} from "@/lib/review/api";
import {
  describeReviewFailure,
  sequenceStatusBadgeClass,
  statusLabel,
} from "@/lib/review/review";
import { useSequence } from "@/lib/review/use-review";

type Answer = Readonly<{
  data?: SequenceDetail;
  error?: unknown;
  response?: { status: number };
}>;

/** Renders one sequence for review, for the id in the address. */
export default function SequenceReview({
  sequenceId,
}: Readonly<{ sequenceId: string }>) {
  const role = useCurrentUser().role;
  const isRep = role === "rep";
  // An admin edits drafts and uses the AI assistant like the rep; approve/cancel stay the rep's.
  const canEditDrafts = isRep || role === "admin";
  const { detail, error, loading, setDetail, reload } = useSequence(sequenceId);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{
    kind: "info" | "error";
    text: string;
  } | null>(null);
  const [expandedStep, setExpandedStep] = useState<number | null>(null);
  const [chatsByStep, setChatsByStep] = useState<
    Record<number, EmailChatState>
  >({});

  function updateStepChat(
    step: number,
    updater: (prev: EmailChatState) => EmailChatState,
  ) {
    setChatsByStep((current) => {
      const prev = current[step] ?? createInitialEmailChatState();
      return { ...current, [step]: updater(prev) };
    });
  }

  /** Runs one action, shows the server's refusal or the new state of the sequence. */
  async function act(
    call: () => Promise<Answer>,
    doneText: string,
  ): Promise<boolean> {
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
      setNotice({
        kind: "error",
        text: describeReviewFailure(result.response?.status, result.error),
      });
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
  const open =
    summary.status === "ready" || summary.status === "needs_attention";
  const anyFailed = emails.some(
    (email) => email.validation_status === "failed",
  );
  const canApprove =
    isRep &&
    summary.status === "ready" &&
    !anyFailed &&
    summary.drafts_approved;
  const path = { sequence_id: sequenceId };
  const subtitleParts = [summary.lead_title, summary.company_name].filter(
    Boolean,
  );

  return (
    <section className="review-page">
      <header className="card review-header-card">
        <div className="review-header-top">
          <div className="review-lead-identity">
            <h1 className="review-lead-name">
              {/* Opens the lead's profile in a new tab so the draft being reviewed stays open. */}
              <Link
                href={`/leads/${summary.lead_id}`}
                target="_blank"
                rel="noopener noreferrer"
              >
                {summary.lead_name}
              </Link>
            </h1>
            {summary.lead_email && (
              <p className="review-lead-meta">
                <span>{summary.lead_email}</span>
              </p>
            )}
            <p className="review-lead-meta">
              {subtitleParts.length > 0 && (
                <span>{subtitleParts.join(" · ")}</span>
              )}
              {subtitleParts.length > 0 && <span aria-hidden="true"> · </span>}
              <span>
                Campaign:{" "}
                <Link href={`/campaigns/${summary.campaign_id}`}>
                  {summary.campaign_name}
                </Link>
              </span>
            </p>
          </div>
          <div className="review-header-status">
            <span className="review-header-status-label">Status</span>
            <span className={sequenceStatusBadgeClass(summary.status)}>
              {statusLabel(summary.status)}
            </span>
          </div>
        </div>
      </header>

      {summary.status === "generating" && (
        <p className="notice notice-info" role="status">
          The emails are being written. This page refreshes by itself.
        </p>
      )}
      {summary.status === "needs_attention" && (
        <p className="notice notice-error" role="status">
          A check failed twice. Edit the emails so every check passes, or
          regenerate them.
        </p>
      )}
      {isRep && open && !summary.drafts_approved && (
        <p className="notice notice-info" role="status">
          Waiting for the admin to review and approve the drafts. Approve
          unlocks afterwards.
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

      <section
        className="card review-guidance-card"
        aria-label="Writing guidance"
      >
        <h2 className="review-section-title">Writing guidance applied</h2>
        {guidance ? (
          <ul className="review-guidance-grid">
            <li className="review-guidance-item">
              <span className="review-guidance-key">Voice</span>
              <span className="review-guidance-value">
                <span className="visually-hidden">Voice: </span>
                {guidance.voice_tone ?? "none"}
              </span>
            </li>
            <li className="review-guidance-item">
              <span className="review-guidance-key">Company size</span>
              <span className="review-guidance-value">
                <span className="visually-hidden">Company size: </span>
                {guidance.size_profile ?? "none"}
              </span>
            </li>
            <li className="review-guidance-item">
              <span className="review-guidance-key">Industry</span>
              <span className="review-guidance-value">
                <span className="visually-hidden">Industry: </span>
                {guidance.industry_profile ?? "none"}
              </span>
            </li>
          </ul>
        ) : (
          <p className="review-guidance-empty">
            No guidance is recorded for this sequence.
          </p>
        )}
      </section>

      <section className="review-emails-section" aria-label="Sequence emails">
        <div className="review-emails-heading">
          <h2 className="review-section-title">
            Sequence emails ({emails.length})
          </h2>
          <p className="review-emails-hint">
            Select an email to inspect validation checks, edit fields, or open
            its scoped AI assistant.
          </p>
        </div>

        {emails.length === 0 && (
          <p>No emails were written for this lead yet.</p>
        )}
        <div className="review-accordion-stack">
          {emails.map((email) => (
            <EmailCard
              key={email.step}
              sequenceId={sequenceId}
              email={email}
              leadName={summary.lead_name}
              expanded={expandedStep === email.step}
              canEdit={canEditDrafts && open}
              busy={busy}
              chatState={
                chatsByStep[email.step] ?? createInitialEmailChatState()
              }
              onToggle={() =>
                setExpandedStep((current) =>
                  current === email.step ? null : email.step,
                )
              }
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
              onIgnoreCheck={(step, check, ignored) =>
                act(
                  () =>
                    setCheckIgnoredSequencesSequenceIdEmailsStepChecksCheckIgnorePut(
                      {
                        path: { ...path, step, check },
                        body: { ignored },
                      },
                    ),
                  ignored
                    ? "Check ignored. The lead stays flagged for attention."
                    : "Check restored.",
                )
              }
              onUpdateChat={(updater) => updateStepChat(email.step, updater)}
            />
          ))}
        </div>
      </section>

      {/* One bar: the sequence actions on the left, the way back to the campaign on the right. */}
      <div className="review-action-bar">
        {isRep && (
          <div className="row-actions review-sequence-actions">
            {open && (
              <button
                className="button"
                type="button"
                disabled={busy || !canApprove}
                title={
                  summary.drafts_approved
                    ? anyFailed
                      ? "A failed check blocks approval"
                      : undefined
                    : "Waiting for the admin to approve the drafts"
                }
                onClick={() =>
                  void act(
                    () =>
                      approveSequenceSequencesSequenceIdApprovePost({ path }),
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
                    "Cancelled.",
                  )
                }
              >
                Cancel
              </button>
            )}
            {summary.status === "approved" && (
              <button
                className="button button-secondary"
                type="button"
                disabled={busy}
                onClick={() =>
                  void act(
                    () =>
                      undoApprovalSequencesSequenceIdUndoApprovalPost({ path }),
                    "Approval undone.",
                  )
                }
              >
                Undo approval
              </button>
            )}
            {summary.status === "rejected" && (
              <button
                className="button button-secondary"
                type="button"
                disabled={busy}
                onClick={() =>
                  void act(
                    () =>
                      undoRejectionSequencesSequenceIdUndoRejectionPost({
                        path,
                      }),
                    "Cancel undone. The lead is back in review.",
                  )
                }
              >
                Undo cancel
              </button>
            )}
          </div>
        )}

        {/* Goes to the campaign page, where every lead of the campaign can be opened (T-272). */}
        <Link
          className="button button-secondary review-back-link"
          href={`/campaigns/${summary.campaign_id}`}
        >
          Go to campaign leads
        </Link>
      </div>
    </section>
  );
}
