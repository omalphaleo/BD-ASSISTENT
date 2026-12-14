"use client";

/**
 * The content of the job queue's "Pending Approval" and "Approved Changes" tabs: what changed
 * while the campaign was paused, and the decision on each item.
 *
 * Needed so an admin approves a paused campaign's edits from facts (T-253, T-255, T-367): only the
 * changed emails, each with its recipient, step, a word diff and the rep's reason, and the
 * removed leads with theirs. Every item has its own status badge; an admin approves or rejects
 * a pending item right on its card (a rejection needs written feedback), or decides all pending
 * items at once. The rep gets "Edit" per email and "Submit All for Approval". Buttons appear only
 * when the server allows them (`can_submit`, `can_approve`, `can_reject`); no rule lives here.
 */
import { useState } from "react";

import DiffText from "@/components/monitor/DiffText";
import NoteDialog from "@/components/monitor/NoteDialog";
import type { PauseChangeItem, PauseReviewResponse } from "@/lib/monitor/api";
import { approvedChanges, unapprovedChanges } from "@/lib/monitor/monitor";
import { formatWhen } from "@/lib/outbox/outbox";

type Props = Readonly<{
  review: PauseReviewResponse;
  /** "pending": items still to decide or fix. "approved": the items an admin approved. */
  view: "pending" | "approved";
  busy: boolean;
  /** Whether the viewer may edit (the server's `can_edit`); otherwise the email opens to read. */
  canEdit: boolean;
  showUnchanged: boolean;
  onToggleUnchanged: (show: boolean) => void;
  onInspect: (messageId: string) => void;
  onSubmit: (overallNote: string) => void;
  onApprove: () => void;
  onReject: (feedback: string) => void;
  /** The admin's one-step approval of their own changes, with an optional overall note. */
  onFinalize: (overallNote: string) => void;
  onApproveItem: (changeId: string) => void;
  onRejectItem: (changeId: string, feedback: string) => void;
}>;

const STEP_NAMES: Record<number, string> = {
  1: "First email",
  2: "Follow-up 1",
  3: "Follow-up 2",
};

function stepName(step: number | null | undefined): string {
  return step ? (STEP_NAMES[step] ?? `Email ${step}`) : "Email";
}

const STATUS_BADGES: Record<string, { label: string; className: string }> = {
  pending: { label: "Pending", className: "badge badge-warn" },
  approved: { label: "Approved", className: "badge badge-ok" },
  rejected: { label: "Rejected", className: "badge badge-danger" },
};

/** What the open dialog is for: submitting, rejecting everything, or rejecting one item. */
type DialogState =
  | { kind: "submit" }
  | { kind: "finalize" }
  | { kind: "reject-all" }
  | { kind: "reject-item"; changeId: string; label: string }
  | null;

export default function PauseReviewPanel({
  review,
  view,
  busy,
  canEdit,
  showUnchanged,
  onToggleUnchanged,
  onInspect,
  onSubmit,
  onApprove,
  onReject,
  onFinalize,
  onApproveItem,
  onRejectItem,
}: Props) {
  const [dialog, setDialog] = useState<DialogState>(null);
  if (!review.session) {
    return (
      <p className="campaign-empty-note">Nothing is waiting for approval.</p>
    );
  }

  const approvedView = view === "approved";
  const items = approvedView
    ? approvedChanges(review)
    : unapprovedChanges(review);
  const hasActions =
    !approvedView &&
    (review.can_submit ||
      review.can_admin_finalize ||
      review.can_approve ||
      review.can_reject);
  const nothingEdited = review.changes.length === 0;

  return (
    <div className="pause-review">
      {items.length === 0 && (
        <p className="campaign-empty-note">
          {approvedView
            ? "No change has been approved yet."
            : nothingEdited
              ? "Nothing has been edited or removed during this pause."
              : review.admin_flow
                ? "Nothing is waiting to be finalized."
                : "Nothing is waiting for approval."}
        </p>
      )}
      {hasActions && (
        <div className="row-actions pause-actions">
          {review.can_submit && (
            <button
              className="button"
              type="button"
              disabled={busy}
              onClick={() => setDialog({ kind: "submit" })}
            >
              Submit All for Approval
            </button>
          )}
          {review.can_admin_finalize && (
            <button
              className="button monitor-approve"
              type="button"
              disabled={busy}
              onClick={() => setDialog({ kind: "finalize" })}
            >
              Approve &amp; Finalize Changes
            </button>
          )}
          {review.can_approve && (
            <button
              className="button monitor-approve"
              type="button"
              disabled={busy}
              onClick={onApprove}
            >
              Approve All
            </button>
          )}
          {review.can_reject && (
            <button
              className="button button-danger"
              type="button"
              disabled={busy}
              onClick={() => setDialog({ kind: "reject-all" })}
            >
              Reject All
            </button>
          )}
        </div>
      )}

      {items.map((change) => (
        <ChangeCard
          key={change.id}
          change={change}
          busy={busy}
          canEdit={canEdit}
          canDecide={review.can_approve && change.status === "pending"}
          onInspect={onInspect}
          onApprove={() => onApproveItem(change.id)}
          onReject={() =>
            setDialog({
              kind: "reject-item",
              changeId: change.id,
              label: change.lead_label,
            })
          }
        />
      ))}

      {!approvedView && (
        <>
          <label className="pause-unchanged-toggle">
            <input
              type="checkbox"
              checked={showUnchanged}
              onChange={(event) => onToggleUnchanged(event.target.checked)}
            />{" "}
            Show unchanged emails
          </label>
          {showUnchanged && (
            <ul className="pause-unchanged">
              {review.unchanged.length === 0 && (
                <li className="monitor-muted">No unchanged emails.</li>
              )}
              {review.unchanged.map((item, index) => (
                <li key={`${item.lead_label}-${item.step}-${index}`}>
                  {item.lead_label} · {stepName(item.step)}
                </li>
              ))}
            </ul>
          )}
        </>
      )}

      {dialog?.kind === "submit" && (
        <NoteDialog
          title="Submit changes for approval"
          label="Overall Change Note (required)"
          hint="Summarise why the campaign was paused and changed. An admin sees this first."
          confirmLabel="Submit to Admin"
          busy={busy}
          onConfirm={(note) => {
            setDialog(null);
            onSubmit(note);
          }}
          onCancel={() => setDialog(null)}
        />
      )}
      {dialog?.kind === "finalize" && (
        <NoteDialog
          title="Approve & finalize your changes"
          label="Overall change note (optional)"
          hint="No second approval is needed: the automatic checks run again, then you can resume."
          confirmLabel="Approve & Finalize"
          optional
          busy={busy}
          onConfirm={(note) => {
            setDialog(null);
            onFinalize(note);
          }}
          onCancel={() => setDialog(null)}
        />
      )}
      {dialog?.kind === "reject-all" && (
        <NoteDialog
          title="Reject all pending changes"
          label="Feedback for the rep"
          hint="The campaign stays paused and the owner is told what to adjust."
          confirmLabel="Send back"
          busy={busy}
          onConfirm={(note) => {
            setDialog(null);
            onReject(note);
          }}
          onCancel={() => setDialog(null)}
        />
      )}
      {dialog?.kind === "reject-item" && (
        <NoteDialog
          title={`Reject change for ${dialog.label}`}
          label="Feedback for the rep"
          hint="Only this change is sent back; the rep fixes it and resubmits."
          confirmLabel="Send back"
          busy={busy}
          onConfirm={(note) => {
            const target = dialog.changeId;
            setDialog(null);
            onRejectItem(target, note);
          }}
          onCancel={() => setDialog(null)}
        />
      )}
    </div>
  );
}

type CardProps = Readonly<{
  change: PauseChangeItem;
  busy: boolean;
  canEdit: boolean;
  canDecide: boolean;
  onInspect: (messageId: string) => void;
  onApprove: () => void;
  onReject: () => void;
}>;

/** One changed item: header with status badge, diff, the rep's reason and the admin's decision. */
function ChangeCard({
  change,
  busy,
  canEdit,
  canDecide,
  onInspect,
  onApprove,
  onReject,
}: CardProps) {
  const removed = change.kind === "lead_removed";
  // A removed lead has no email left to open; every other card opens its exact email step.
  const openable = !removed && Boolean(change.message_id);
  const badge = STATUS_BADGES[change.status] ?? STATUS_BADGES.pending;
  return (
    <article className="pause-change">
      <header className="pause-change-head">
        <div>
          <h3 className="pause-change-title">
            {openable ? (
              <button
                className="pause-change-link"
                type="button"
                onClick={() => onInspect(change.message_id as string)}
              >
                {change.lead_label}
              </button>
            ) : (
              change.lead_label
            )}
          </h3>
          {change.recipient_address && (
            <p className="pause-change-address">{change.recipient_address}</p>
          )}
        </div>
        <span className={removed ? "badge badge-danger" : "badge badge-info"}>
          {removed ? "Removed Lead" : stepName(change.step)}
        </span>
        <span className={badge.className}>{badge.label}</span>
      </header>

      {removed ? (
        <p className="pause-removed-note">
          Deleted: {change.removed_steps.map(stepName).join(", ")}
        </p>
      ) : (
        change.sections.map((section) => (
          <div key={section.name} className="pause-change-section">
            <p className="pause-change-name">{section.name}</p>
            <DiffText before={section.before} after={section.after} />
          </div>
        ))
      )}

      <div className="pause-reason-callout">
        <span className="pause-callout-title">
          {removed ? "Reason for removal" : "Reason for edit"}
        </span>
        <p className="pause-callout-body">{change.change_reason}</p>
        <p className="pause-callout-footer">
          {change.changed_by_email ?? "Unknown"} ·{" "}
          {formatWhen(change.changed_at)}
        </p>
      </div>

      {change.status !== "pending" && (
        <div
          className={`pause-callout pause-callout-${change.status === "approved" ? "ok" : "danger"}`}
        >
          <span className="pause-callout-title">
            {change.status === "approved"
              ? "Approved by an admin"
              : "Sent back by an admin"}
          </span>
          {change.admin_feedback && (
            <p className="pause-callout-body">{change.admin_feedback}</p>
          )}
          <p className="pause-callout-footer">
            {change.reviewed_by_email ?? "Unknown"}
            {change.reviewed_at ? ` · ${formatWhen(change.reviewed_at)}` : ""}
          </p>
        </div>
      )}

      <div className="row-actions">
        {openable && (
          <button
            className="button button-secondary"
            type="button"
            onClick={() => onInspect(change.message_id as string)}
          >
            {canEdit ? "Inspect / Edit" : "Inspect"}
          </button>
        )}
        {canDecide && (
          <>
            <button
              className="button monitor-approve"
              type="button"
              disabled={busy}
              aria-label={`Approve change for ${change.lead_label}`}
              onClick={onApprove}
            >
              Approve
            </button>
            <button
              className="button button-danger"
              type="button"
              disabled={busy}
              aria-label={`Reject change for ${change.lead_label}`}
              onClick={onReject}
            >
              Reject
            </button>
          </>
        )}
      </div>
    </article>
  );
}
