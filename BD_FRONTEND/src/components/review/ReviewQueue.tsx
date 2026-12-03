"use client";

/**
 * The review queue (task M4-B5): drafted sequences grouped Ready, Needs attention, Generating,
 * Approved and Rejected, with bulk approval for the clean ones.
 *
 * Needed so a rep sees every sequence waiting for them at a glance and can approve the clean ones
 * together, but only after seeing the list (D-091): ticking rows and pressing "Approve selected"
 * first shows exactly which sequences will be approved and asks for confirmation. Only Ready rows
 * with no warning and no failed check get a checkbox; the server re-checks every sequence and
 * says which it left out. Managers and admins see the queue read-only. Holds no rule.
 */
import Link from "next/link";
import { useState } from "react";

import { useCurrentUser } from "@/lib/auth-context";
import {
  bulkApproveSequencesBulkApprovePost,
  type BulkApproveResponse,
  type SequenceSummary,
} from "@/lib/review/api";
import {
  describeReviewFailure,
  groupSequences,
  isCleanReady,
  skipLabel,
} from "@/lib/review/review";
import { useReviewQueue } from "@/lib/review/use-review";

/** Renders the queue, for one campaign when `campaignId` is given. */
export default function ReviewQueue({ campaignId }: Readonly<{ campaignId?: string }>) {
  const isRep = useCurrentUser().role === "rep";
  const { items, total, error, loading, reload } = useReviewQueue(campaignId);
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [result, setResult] = useState<BulkApproveResponse | null>(null);

  const byId = new Map(items.map((item) => [item.id, item]));
  const clean = items.filter(isCleanReady);
  const chosen = [...selected].map((id) => byId.get(id)).filter((i): i is SequenceSummary => !!i);

  function toggle(id: string) {
    setConfirming(false);
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function approveSelected() {
    setBusy(true);
    setFailure(null);
    try {
      const answer = await bulkApproveSequencesBulkApprovePost({
        body: { sequence_ids: chosen.map((item) => item.id) },
      });
      if (answer.data) {
        setResult(answer.data);
        setSelected(new Set());
        setConfirming(false);
        reload();
      } else {
        setFailure(describeReviewFailure(answer.response?.status, answer.error));
      }
    } catch {
      setFailure(describeReviewFailure(undefined));
    }
    setBusy(false);
  }

  if (loading) {
    return (
      <section className="fit-page review-queue-page">
        <p aria-live="polite">Loading…</p>
      </section>
    );
  }
  if (error) {
    return (
      <section className="fit-page review-queue-page">
        <p className="notice notice-error" role="alert">
          {error}
        </p>
      </section>
    );
  }

  const groups = groupSequences(items);
  return (
    <section className="fit-page review-queue-page">
      <h1>Review</h1>
      <p>
        {total === 0
          ? "Nothing to review yet. Drafted sequences appear here once a campaign finishes writing."
          : `${total} sequence${total === 1 ? "" : "s"}${campaignId ? " in this campaign" : ""}. Open one to read, edit and approve it.`}
      </p>
      {campaignId && (
        <p>
          <Link href={`/campaigns/${campaignId}`}>Back to the campaign</Link>
        </p>
      )}

      {result && (
        <div className="notice notice-info" role="status">
          <p>
            Approved {result.approved.length} sequence{result.approved.length === 1 ? "" : "s"}.
            {result.skipped.length > 0 && ` ${result.skipped.length} left for one-by-one review:`}
          </p>
          {result.skipped.length > 0 && (
            <ul>
              {result.skipped.map((skip) => (
                <li key={skip.sequence_id}>
                  {byId.get(skip.sequence_id)?.lead_name ?? "A sequence"}: {skipLabel(skip.reason)}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {failure && (
        <p className="notice notice-error" role="alert">
          {failure}
        </p>
      )}

      {isRep && clean.length > 0 && (
        <div className="row-actions">
          <button
            className="button button-secondary"
            type="button"
            onClick={() => {
              setConfirming(false);
              setSelected(selected.size === clean.length ? new Set() : new Set(clean.map((i) => i.id)));
            }}
          >
            {selected.size === clean.length ? "Clear selection" : `Select all ${clean.length} clean`}
          </button>
          <button
            className="button"
            type="button"
            disabled={busy || chosen.length === 0}
            onClick={() => setConfirming(true)}
          >
            Approve selected ({chosen.length})
          </button>
        </div>
      )}

      {confirming && chosen.length > 0 && (
        <div className="notice notice-info" role="group" aria-label="Confirm bulk approval">
          <p>These {chosen.length} sequences have no warnings and no failed checks. Approve them?</p>
          <ul>
            {chosen.map((item) => (
              <li key={item.id}>
                {item.lead_name}
                {item.company_name ? ` · ${item.company_name}` : ""}
              </li>
            ))}
          </ul>
          <div className="row-actions">
            <button className="button" type="button" disabled={busy} onClick={() => void approveSelected()}>
              Confirm approval
            </button>
            <button
              className="button button-secondary"
              type="button"
              disabled={busy}
              onClick={() => setConfirming(false)}
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      <div className="fit-scroll">
        {groups.map((group) => (
          <section key={group.status} aria-label={group.label}>
            <h2>
              {group.label} ({group.items.length})
            </h2>
            <table className="data-table">
              <caption className="visually-hidden">{group.label} sequences</caption>
              <thead>
                <tr>
                  {isRep && group.status === "ready" && <th scope="col">Select</th>}
                  <th scope="col">Lead</th>
                  <th scope="col">Company</th>
                  <th scope="col">Campaign</th>
                  <th scope="col">Checks</th>
                  <th scope="col" />
                </tr>
              </thead>
              <tbody>
                {group.items.map((item) => (
                  <tr key={item.id}>
                    {isRep && group.status === "ready" && (
                      <td>
                        {isCleanReady(item) ? (
                          <input
                            type="checkbox"
                            aria-label={`Select ${item.lead_name}`}
                            checked={selected.has(item.id)}
                            onChange={() => toggle(item.id)}
                          />
                        ) : null}
                      </td>
                    )}
                    <td>{item.lead_name}</td>
                    <td>{item.company_name ?? "—"}</td>
                    <td>{item.campaign_name}</td>
                    <td>
                      {item.failure_count > 0
                        ? `${item.failure_count} failed`
                        : item.warning_count > 0
                          ? `${item.warning_count} warning${item.warning_count === 1 ? "" : "s"}`
                          : "Clean"}
                    </td>
                    <td>
                      <Link href={`/review/${item.id}`}>Open</Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        ))}
      </div>
    </section>
  );
}
