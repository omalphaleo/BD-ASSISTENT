"use client";

/**
 * The compact strip above the job queue that explains a paused campaign's change state.
 *
 * Needed so the rep and the admin see, without opening anything, why the campaign was paused,
 * what the rep said about the changes and whether an admin sent them back or approved them
 * (T-253, T-255, T-367). It shows callouts (pause reason, overall change note, admin feedback or
 * the green approval banner) and one button that jumps to the right tab of the job queue, where
 * the diffs and decisions live. It decides nothing: every fact comes from the server's review.
 */
import type { PauseReviewResponse } from "@/lib/monitor/api";
import { unapprovedChanges } from "@/lib/monitor/monitor";
import { formatWhen } from "@/lib/outbox/outbox";

type Props = Readonly<{
  review: PauseReviewResponse;
  /** Opens the "Pending Approval" tab and scrolls to it. */
  onReview: () => void;
  /** Opens the "Approved Changes" tab and scrolls to it. */
  onViewApproved: () => void;
}>;

type CalloutProps = Readonly<{
  title: string;
  tone: "info" | "note" | "danger" | "ok";
  body: string;
  footer: string;
}>;

function Callout({ title, tone, body, footer }: CalloutProps) {
  return (
    <div className={`pause-callout pause-callout-${tone}`}>
      <span className="pause-callout-title">{title}</span>
      <p className="pause-callout-body">{body}</p>
      <p className="pause-callout-footer">{footer}</p>
    </div>
  );
}

function byline(
  email: string | null | undefined,
  when: string | null | undefined,
) {
  return [email ?? "Unknown", when ? formatWhen(when) : null]
    .filter(Boolean)
    .join(" · ");
}

export default function PauseSummaryStrip({
  review,
  onReview,
  onViewApproved,
}: Props) {
  const { session } = review;
  if (!session) return null;
  const live = ["open", "submitted", "rejected"].includes(session.status);
  // A finished approval stays the "latest session"; only show it while the campaign is still
  // paused, so a running campaign does not carry an old banner.
  const approvedNow =
    session.status === "approved" && review.campaign_status === "paused";
  if (!live && !approvedNow) return null;

  const unapproved = unapprovedChanges(review).length;
  return (
    <section className="pause-strip" aria-label="Pause summary">
      <div className="pause-strip-callouts">
        {approvedNow ? (
          <Callout
            title="Approved by an admin"
            tone="ok"
            body={
              session.admin_feedback
                ? `All pause changes approved. Ready to resume campaign. ${session.admin_feedback}`
                : "All pause changes approved. Ready to resume campaign."
            }
            footer={byline(session.reviewed_by_email, session.reviewed_at)}
          />
        ) : (
          <>
            <Callout
              title="Pause reason"
              tone="info"
              body={session.pause_reason}
              footer={byline(session.paused_by_email, session.paused_at)}
            />
            {session.overall_change_note && (
              <Callout
                title="Overall change note"
                tone="note"
                body={session.overall_change_note}
                footer={byline(
                  session.submitted_by_email,
                  session.submitted_at,
                )}
              />
            )}
            {session.status === "submitted" && !review.can_approve && (
              <Callout
                title="Waiting for Admin Approval"
                tone="note"
                body="Submitted to Admin. Once approved, you can resume the campaign."
                footer={byline(
                  session.submitted_by_email,
                  session.submitted_at,
                )}
              />
            )}
            {session.status === "rejected" && (
              <Callout
                title="Sent back by an admin"
                tone="danger"
                body={session.admin_feedback ?? "No feedback was written."}
                footer={byline(session.reviewed_by_email, session.reviewed_at)}
              />
            )}
          </>
        )}
      </div>
      {approvedNow && review.changes.length > 0 && (
        <button className="button" type="button" onClick={onViewApproved}>
          View approved changes
        </button>
      )}
      {live && unapproved > 0 && (
        <button className="button" type="button" onClick={onReview}>
          {review.admin_flow
            ? `Review ${unapproved} ${unapproved === 1 ? "change" : "changes"} to finalize →`
            : `Review ${unapproved} pending ${unapproved === 1 ? "change" : "changes"} →`}
        </button>
      )}
    </section>
  );
}
