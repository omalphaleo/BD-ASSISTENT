"use client";

/**
 * The review screen of one lead's three-email sequence (task M4-B5, refactored for accordion + AI).
 *
 * Needed so the rep can inspect each email in a collapsible accordion, refine individual emails
 * or fields with an isolated per-email AI assistant, save edits and cancel the sequence. Approval is
 * per lead (T-224): the rep requests it from the campaign's Leads table; here the admin approves
 * the lead or rejects it with feedback, and the rep sees that feedback. Editing an approved lead
 * that has not been sent is allowed and takes its approval away on the server. Admins edit and use
 * the AI assistant like the rep (T-206); an admin who does not own the campaign may only edit and regenerate. Every action calls the
 * server and shows its answer.
 */
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import {
  createInitialEmailChatState,
  type EmailChatState,
} from "@/components/review/EmailAiChat";
import EmailCard from "@/components/review/EmailCard";
import { useCurrentUser } from "@/lib/auth-context";
import { requestApprovalCampaignsSequencesSequenceIdRequestApprovalPost } from "@/lib/campaigns/api";
import { adminCanDecideLead } from "@/lib/campaigns/campaigns";
import {
  approveSequenceSequencesSequenceIdApprovePost,
  editEmailSequencesSequenceIdEmailsStepPatch,
  rejectSequenceSequencesSequenceIdRejectPost,
  sendBackSequenceSequencesSequenceIdSendBackPost,
  setCheckIgnoredSequencesSequenceIdEmailsStepChecksCheckIgnorePut,
  undoRejectionSequencesSequenceIdUndoRejectionPost,
  type SequenceDetail,
} from "@/lib/review/api";
import {
  describeReviewFailure,
  sequenceStatusBadgeClass,
  statusLabel,
} from "@/lib/review/review";
import { useSequence } from "@/lib/review/use-review";
import Button from "@/components/ui/Button";
import Skeleton from "@/components/ui/Skeleton";

/** The longest feedback the server accepts when an admin rejects a lead. */
const MAX_FEEDBACK_CHARS = 1000;
/** The longest note the server accepts on a special-approval request (T-247). */
const MAX_APPROVAL_NOTE_CHARS = 500;

type Answer = Readonly<{
  data?: SequenceDetail;
  error?: unknown;
  response?: { status: number };
}>;

/** Renders one sequence for review, for the id in the address. */
export default function SequenceReview({ sequenceId }: Readonly<{ sequenceId: string }>) {
  const user = useCurrentUser();
  const role = user.role;
  const isRep = role === "rep";
  // An admin edits drafts and uses the AI assistant like the rep; cancel stays the rep's.
  const canEditDrafts = isRep || role === "admin";
  const { detail, error, loading, setDetail, reload } = useSequence(sequenceId);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{
    kind: "info" | "error";
    text: string;
  } | null>(null);
  const [expandedStep, setExpandedStep] = useState<number | null>(null);
  // The admin's reject box (T-224): open flag and the feedback text.
  const [rejecting, setRejecting] = useState(false);
  const [feedback, setFeedback] = useState("");
  // The rep's special-approval panel (T-247): open flag, note text, and whether this visit sent one.
  const [requesting, setRequesting] = useState(false);
  const [requestNote, setRequestNote] = useState("");
  const [requestSent, setRequestSent] = useState(false);
  // Bumped on every "Request special approval" click so the effect below also runs when the panel
  // is already open; the refs point at the panel card and its textarea.
  const [requestFocusTick, setRequestFocusTick] = useState(0);
  const requestBoxRef = useRef<HTMLDivElement>(null);
  const requestNoteRef = useRef<HTMLTextAreaElement>(null);
  const [chatsByStep, setChatsByStep] = useState<Record<number, EmailChatState>>({});

  // After the panel is in the DOM, scroll the whole card (textarea and "Send to admin") into view
  // and put the cursor in the note. "nearest" avoids a jump when it is already visible; focus uses
  // preventScroll so it does not fight the smooth scroll.
  useEffect(() => {
    if (requestFocusTick === 0) return;
    const frame = requestAnimationFrame(() => {
      requestBoxRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
      requestNoteRef.current?.focus({ preventScroll: true });
    });
    return () => cancelAnimationFrame(frame);
  }, [requestFocusTick]);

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

  if (loading) return <Skeleton label="Loading…" lines={6} />;
  if (!detail) {
    return (
      <p className="notice notice-error" role="alert">
        {error ?? describeReviewFailure(404)}
      </p>
    );
  }

  const { summary, emails, guidance } = detail;
  const open = summary.status === "ready" || summary.status === "needs_attention";
  // An approved sequence stays editable until the campaign starts; the server refuses otherwise.
  // A lead waiting for approval is frozen for the rep; the reviewing admin may still edit it.
  const editable =
    open ||
    summary.status === "approved" ||
    (role === "admin" && summary.status === "waiting_for_approval");
  const adminDecides = role === "admin" && adminCanDecideLead(summary, user.id);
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
      {isRep && summary.approval_state === "approved" && (
        <p className="notice notice-info" role="status">
          This lead is approved. Changing an email takes the approval away and you must request it
          again.
        </p>
      )}
      {isRep && summary.approval_state === "changes_requested" && (
        <p className="notice notice-info" role="status">
          The admin rejected this lead
          {summary.approval_feedback ? `: ${summary.approval_feedback}` : "."} Edit the emails, then
          use Request approval again on the campaign page.
        </p>
      )}
      {adminDecides && summary.approval_state === "requested" && (
        <p className="notice notice-info" role="status">
          The rep asked for approval. Review the emails, then approve or reject this lead.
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
              usedKnowledge={detail.used_knowledge_items ?? []}
              leadName={summary.lead_name}
              expanded={expandedStep === email.step}
              canEdit={canEditDrafts && editable}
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

      {adminDecides && summary.approval_state === "requested" && summary.approval_request_note && (
        <div className="card approval-request-note">
          <strong>Note from the rep</strong>
          <p>{summary.approval_request_note}</p>
        </div>
      )}
      {adminDecides && (
        <div className="row-actions review-sequence-actions">
          <Button variant="primary"
            disabled={busy}
            onClick={() =>
              void act(
                () => approveSequenceSequencesSequenceIdApprovePost({ path }),
                "Approved. The rep can now send to this lead.",
              )
            }
          >
            Approve
          </Button>
          {summary.approval_state === "requested" && (
            <Button
              disabled={busy}
              aria-expanded={rejecting}
              onClick={() => setRejecting((value) => !value)}
            >
              Reject
            </Button>
          )}
        </div>
      )}
      {adminDecides && rejecting && (
        <div className="card approval-reject-box">
          <label htmlFor="reject-feedback">What should the rep change?</label>
          <textarea
            id="reject-feedback"
            maxLength={MAX_FEEDBACK_CHARS}
            rows={3}
            value={feedback}
            onChange={(event) => setFeedback(event.target.value)}
          />
          <div className="row-actions">
            <Button variant="primary"
              disabled={busy || feedback.trim().length === 0}
              onClick={async () => {
                const sent = await act(
                  () => sendBackSequenceSequencesSequenceIdSendBackPost({ path, body: { feedback } }),
                  "Sent back to the rep with your feedback.",
                );
                if (sent) {
                  setRejecting(false);
                  setFeedback("");
                }
              }}
            >
              Submit
            </Button>
            <Button
              onClick={() => setRejecting(false)}
            >
              Cancel
            </Button>
          </div>
        </div>
      )}

      {/* One bar: the rep's special-approval request and undo on the left; Cancel and the way back
          to the campaign on the right (T-247). */}
      <div className="review-action-bar">
        {isRep && (
          <div className="row-actions review-sequence-actions">
            {/* Opens the note panel below; nothing is sent until "Send to admin" (T-247). */}
            {summary.status === "ready" && (
              <Button variant="primary"
                disabled={busy}
                aria-expanded={requesting}
                onClick={() => {
                  setRequesting(true);
                  setRequestFocusTick((tick) => tick + 1);
                }}
              >
                Request special approval
              </Button>
            )}
            {summary.status === "waiting_for_approval" && (
              <span className="badge badge-warn">Waiting for approval</span>
            )}
            {summary.status === "rejected" && (
              <Button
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
              </Button>
            )}
          </div>
        )}

        <div className="review-action-right">
          {isRep && open && (
            <Button
              disabled={busy}
              onClick={() =>
                void act(
                  () => rejectSequenceSequencesSequenceIdRejectPost({ path }),
                  "Cancelled.",
                )
              }
            >
              Cancel
            </Button>
          )}
          {/* Goes to the campaign page, where every lead of the campaign can be opened (T-272). */}
          <Link
            className="button button-secondary review-back-link"
            href={`/campaigns/${summary.campaign_id}`}
          >
            Go to campaign leads
          </Link>
        </div>
      </div>

      {isRep && summary.status === "ready" && requesting && (
        <div className="card approval-request-box" ref={requestBoxRef}>
          <label htmlFor="approval-request-note">Note for the admin (optional)</label>
          <textarea
            id="approval-request-note"
            ref={requestNoteRef}
            maxLength={MAX_APPROVAL_NOTE_CHARS}
            rows={3}
            value={requestNote}
            onChange={(event) => setRequestNote(event.target.value)}
          />
          <p className="field-hint">
            {requestNote.length}/{MAX_APPROVAL_NOTE_CHARS}
          </p>
          <div className="row-actions">
            <Button variant="primary"
              disabled={busy}
              onClick={async () => {
                // An empty note sends none; the server trims and stores a blank note as none too.
                const note = requestNote.trim();
                const sent = await act(
                  () =>
                    requestApprovalCampaignsSequencesSequenceIdRequestApprovalPost({
                      path,
                      body: note ? { note } : undefined,
                    }),
                  "Approval requested. The admin has been notified.",
                );
                if (sent) {
                  setRequesting(false);
                  setRequestSent(true);
                  setRequestNote("");
                }
              }}
            >
              Send to admin
            </Button>
            <Button
              onClick={() => setRequesting(false)}
            >
              Close
            </Button>
          </div>
        </div>
      )}
      {isRep &&
        summary.status === "waiting_for_approval" &&
        (requestSent || summary.approval_request_note) && (
          <div className="card approval-request-box" role="status">
            <strong>Special approval requested</strong>
            {summary.approval_request_note && (
              <p>
                <span className="field-hint">Your note: </span>
                {summary.approval_request_note}
              </p>
            )}
          </div>
        )}
    </section>
  );
}
