"use client";

/**
 * The expanded area of a Review list row (T-535): Lead details, Email preview, Validation results.
 *
 * Needed so a rep or admin can look at one sequence of a campaign without leaving the list. The
 * component is only mounted when its row is opened, so the sequence is requested on demand (the
 * existing sequence detail endpoint, nothing new). It shows the campaign's first sequence in
 * review order, the same one the row's Review button opens. Read only; holds no rule.
 */
import Link from "next/link";

import ReviewIcon from "@/components/review/ReviewIcons";
import Skeleton from "@/components/ui/Skeleton";
import type { EmailDetail, SequenceDetail } from "@/lib/review/api";
import type { CampaignRowData } from "@/lib/review/campaign-rows";
import { checkLabel, statusLabel } from "@/lib/review/review";
import { useSequence } from "@/lib/review/use-review";

/** What the Validation panel lists: the open problems plus the passed and ignored counts. */
export type ValidationSummary = Readonly<{
  issues: ReadonlyArray<
    Readonly<{ key: string; status: "failed" | "warning"; label: string; message: string }>
  >;
  passed: number;
  ignored: number;
  total: number;
}>;

/** Collects every check of every email of the sequence; ignored failures are only counted. */
export function summarizeValidation(emails: readonly EmailDetail[]): ValidationSummary {
  const issues: Array<ValidationSummary["issues"][number]> = [];
  let passed = 0;
  let ignored = 0;
  let total = 0;
  for (const email of emails) {
    for (const check of email.checks) {
      total += 1;
      if (check.ignored) ignored += 1;
      else if (check.status === "passed") passed += 1;
      else if (check.status === "failed" || check.status === "warning") {
        issues.push({
          key: `${email.step}-${check.check}`,
          status: check.status,
          label: `Email ${email.step}: ${checkLabel(check.check)}`,
          message: check.message,
        });
      }
    }
  }
  return { issues, passed, ignored, total };
}

/** The first email of a sequence (step 1), or the first one it has. */
function firstEmail(detail: SequenceDetail): EmailDetail | undefined {
  return detail.emails.find((email) => email.step === 1) ?? detail.emails[0];
}

/** Renders the three panels for the row's first sequence. */
export default function ReviewRowDetails({
  row,
  campaignView,
}: Readonly<{ row: CampaignRowData; campaignView: boolean }>) {
  const first = row.sequences[0];
  const { detail, error, loading, reload } = useSequence(first.id);

  if (loading) return <Skeleton label="Loading the sequence…" lines={3} />;
  if (error || !detail) {
    return (
      <p className="notice notice-error" role="alert">
        {error ?? "This sequence could not be loaded."}{" "}
        <button type="button" className="link-button" onClick={reload}>
          Try again
        </button>
      </p>
    );
  }

  const summary = detail.summary;
  const email = firstEmail(detail);
  const validation = summarizeValidation(detail.emails);
  return (
    <div className="review-row-panels">
      <section className="review-panel" aria-label="Lead details">
        <h3>Lead details</h3>
        <dl className="review-panel-facts">
          <dt>Name</dt>
          <dd>{summary.lead_name}</dd>
          {summary.lead_title && (
            <>
              <dt>Title</dt>
              <dd>{summary.lead_title}</dd>
            </>
          )}
          <dt>Company</dt>
          <dd>{summary.company_name ?? "—"}</dd>
          {summary.lead_email && (
            <>
              <dt>Email</dt>
              <dd>{summary.lead_email}</dd>
            </>
          )}
          <dt>Campaign</dt>
          <dd>{summary.campaign_name}</dd>
          <dt>Status</dt>
          <dd>{statusLabel(summary.status)}</dd>
          <dt>Sequence</dt>
          <dd>
            1 of {row.sequences.length.toLocaleString("en-US")} shown
          </dd>
        </dl>
        {!campaignView && (
          <Link className="review-panel-link" href={`/review?campaign=${row.campaignId}`}>
            See all sequences of this campaign
          </Link>
        )}
      </section>

      <section className="review-panel" aria-label="Email preview">
        <h3>Email preview</h3>
        {email ? (
          <>
            <p className="review-email-subject">{email.subject ?? "(no subject)"}</p>
            {/* Plain text only: React escapes it, the saved body is never injected as HTML. */}
            <pre className="review-email-body">{email.body}</pre>
          </>
        ) : (
          <p className="muted">This sequence has no email text yet.</p>
        )}
      </section>

      <section className="review-panel" aria-label="Validation results">
        <h3>Validation results</h3>
        {validation.total === 0 ? (
          <p className="muted">No checks have run yet.</p>
        ) : (
          <>
            {validation.issues.length > 0 && (
              <ul className="review-validation-list">
                {validation.issues.map((issue) => (
                  <li key={issue.key} data-status={issue.status}>
                    <ReviewIcon kind={issue.status === "failed" ? "fail" : "warning"} size={16} />
                    <span>
                      <strong>{issue.label}</strong>
                      <span className="review-validation-message">{issue.message}</span>
                    </span>
                  </li>
                ))}
              </ul>
            )}
            <p className="review-validation-passed" data-clean={validation.issues.length === 0}>
              <ReviewIcon kind="pass" size={16} />
              {validation.passed} of {validation.total} checks passed
              {validation.ignored > 0 ? ` (${validation.ignored} ignored)` : ""}
            </p>
          </>
        )}
      </section>
    </div>
  );
}
