"use client";

/**
 * The review queue (tasks M4-B5, T-275, T-222): drafted sequences grouped by campaign in
 * collapsible cards, each split into Ready, Needs attention, Generating, Approved and Cancelled.
 *
 * Needed so a rep sees every sequence campaign by campaign and can open one to read and edit it.
 * The queue only lists and links: approval is requested per lead from the campaign
 * page (T-224), so there is no per-sequence or bulk approval here. Holds no rule.
 */
import Link from "next/link";

import CampaignReviewCard from "@/components/review/CampaignReviewCard";
import { groupByCampaign } from "@/lib/review/review";
import { useReviewQueue } from "@/lib/review/use-review";

/** Renders the queue, for one campaign when `campaignId` is given. */
export default function ReviewQueue({ campaignId }: Readonly<{ campaignId?: string }>) {
  const { items, total, error, loading } = useReviewQueue(campaignId);
  const campaigns = groupByCampaign(items);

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
              : `${total} sequence${total === 1 ? "" : "s"}${campaignId ? " in this campaign" : ""}. Open one to read and edit it.`}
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

      <div className="review-campaign-list">
        {campaigns.map((campaign, index) => (
          <CampaignReviewCard
            key={campaign.campaignId}
            campaign={campaign}
            // Open where there is work (Ready sequences); when none has, open the first one so
            // the page never looks empty. A single-campaign view (?campaign=) is always open.
            defaultOpen={
              Boolean(campaignId) ||
              campaign.hasReady ||
              (index === 0 && !campaigns.some((other) => other.hasReady))
            }
          />
        ))}
      </div>
    </section>
  );
}
