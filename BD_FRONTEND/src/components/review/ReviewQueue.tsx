"use client";

/**
 * The review queue (tasks M4-B5 and T-275): drafted sequences grouped by campaign in collapsible
 * cards, each split into Ready, Needs attention, Generating, Approved and Cancelled, with bulk
 * approval of a campaign's clean Ready sequences.
 *
 * Needed so a rep sees every sequence waiting for them campaign by campaign and can approve the
 * clean ones together, but only after seeing the list (D-091): ticking rows and pressing
 * "Approve selected" in a campaign first shows exactly which of its sequences will be approved
 * and asks for confirmation. Only Ready rows with no warning and no failed check get a checkbox;
 * the server re-checks every sequence and says which it left out. Managers and admins see the
 * queue read-only. Holds no rule.
 */
import Link from "next/link";
import { useState } from "react";

import CampaignReviewCard from "@/components/review/CampaignReviewCard";
import { useCurrentUser } from "@/lib/auth-context";
import {
  bulkApproveSequencesBulkApprovePost,
  type BulkApproveResponse,
  type SequenceSummary,
} from "@/lib/review/api";
import {
  describeReviewFailure,
  groupByCampaign,
  skipLabel,
  type CampaignGroup,
} from "@/lib/review/review";
import { useReviewQueue } from "@/lib/review/use-review";

/** Renders the queue, for one campaign when `campaignId` is given. */
export default function ReviewQueue({
  campaignId,
}: Readonly<{ campaignId?: string }>) {
  const isRep = useCurrentUser().role === "rep";
  const { items, total, error, loading, reload } = useReviewQueue(campaignId);
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  // The campaign whose ticked rows are waiting for confirmation (one campaign at a time).
  const [confirmingId, setConfirmingId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [result, setResult] = useState<BulkApproveResponse | null>(null);

  const byId = new Map(items.map((item) => [item.id, item]));
  const campaigns = groupByCampaign(items);
  const confirming = campaigns.find(
    (campaign) => campaign.campaignId === confirmingId,
  );
  // The ticked clean Ready rows of the campaign being confirmed: exactly what will be sent.
  const chosen: SequenceSummary[] = confirming
    ? confirming.cleanReady.filter((item) => selected.has(item.id))
    : [];

  function toggle(id: string) {
    setConfirmingId(null);
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  /** Ticks all clean rows of one campaign, or unticks them when they are all ticked. */
  function toggleAllClean(campaign: CampaignGroup) {
    setConfirmingId(null);
    setSelected((current) => {
      const next = new Set(current);
      const allTicked = campaign.cleanReady.every((item) =>
        current.has(item.id),
      );
      for (const item of campaign.cleanReady) {
        if (allTicked) next.delete(item.id);
        else next.add(item.id);
      }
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
        setConfirmingId(null);
        reload();
      } else {
        setFailure(
          describeReviewFailure(answer.response?.status, answer.error),
        );
      }
    } catch {
      setFailure(describeReviewFailure(undefined));
    }
    setBusy(false);
  }

  if (loading) {
    return (
      <section className="ui-page review-queue-page">
        <p aria-live="polite">Loading…</p>
      </section>
    );
  }
  if (error) {
    return (
      <section className="ui-page review-queue-page">
        <p className="notice notice-error" role="alert">
          {error}
        </p>
      </section>
    );
  }

  // Same page shell as /campaigns (T-276): `ui-page` with a white `card ui-page-header` on top.
  return (
    <section className="ui-page review-queue-page">
      <header className="card ui-page-header">
        <div className="ui-page-header-info">
          <h1 className="ui-page-title">Review</h1>
          <p className="ui-page-subtitle">
            {total === 0
              ? "Nothing to review yet. Drafted sequences appear here once a campaign finishes writing."
              : `${total} sequence${total === 1 ? "" : "s"}${campaignId ? " in this campaign" : ""}. Open one to read, edit and approve it.`}
          </p>
        </div>
        {campaignId && (
          <div className="ui-page-header-actions">
            <Link
              className="button button-secondary"
              href={`/campaigns/${campaignId}`}
            >
              Back to the campaign
            </Link>
          </div>
        )}
      </header>

      {result && (
        <div className="notice notice-info" role="status">
          <p>
            Approved {result.approved.length} sequence
            {result.approved.length === 1 ? "" : "s"}.
            {result.skipped.length > 0 &&
              ` ${result.skipped.length} left for one-by-one review:`}
          </p>
          {result.skipped.length > 0 && (
            <ul>
              {result.skipped.map((skip) => (
                <li key={skip.sequence_id}>
                  {byId.get(skip.sequence_id)?.lead_name ?? "A sequence"}:{" "}
                  {skipLabel(skip.reason)}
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

      {confirming && chosen.length > 0 && (
        <div
          className="notice notice-info"
          role="group"
          aria-label="Confirm bulk approval"
        >
          <p>
            These {chosen.length} sequences of {confirming.campaignName} have no
            warnings and no failed checks. Approve them?
          </p>
          <ul>
            {chosen.map((item) => (
              <li key={item.id}>
                {item.lead_name}
                {item.company_name ? ` · ${item.company_name}` : ""}
              </li>
            ))}
          </ul>
          <div className="row-actions">
            <button
              className="button"
              type="button"
              disabled={busy}
              onClick={() => void approveSelected()}
            >
              Confirm approval
            </button>
            <button
              className="button button-secondary"
              type="button"
              disabled={busy}
              onClick={() => setConfirmingId(null)}
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      <div className="review-campaign-list">
        {campaigns.map((campaign, index) => (
          <CampaignReviewCard
            key={campaign.campaignId}
            campaign={campaign}
            isRep={isRep}
            selected={selected}
            // Open where there is work (Ready sequences); when none has, open the first one so
            // the page never looks empty. A single-campaign view (?campaign=) is always open.
            defaultOpen={
              Boolean(campaignId) ||
              campaign.hasReady ||
              (index === 0 && !campaigns.some((other) => other.hasReady))
            }
            busy={busy}
            onToggle={toggle}
            onToggleAllClean={toggleAllClean}
            onApprove={(target) => setConfirmingId(target.campaignId)}
          />
        ))}
      </div>
    </section>
  );
}
