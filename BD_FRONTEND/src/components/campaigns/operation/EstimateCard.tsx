"use client";

/**
 * The completion estimate of a campaign (task M5-A8).
 *
 * Needed so the rep sees when the campaign can finish under the limits before and while it runs,
 * with the server's warnings (target date not met, the one-week target of D-029 unreachable)
 * highlighted and the assumptions always shown beside the dates (D-083). Read-only for everyone;
 * the numbers come from the server.
 */
import { getEstimateCampaignsCampaignIdEstimateGet } from "@/lib/outbox/api";
import {
  assumptionLabel,
  describeReadFailure,
  warningLabel,
} from "@/lib/campaigns/operation/helpers";
import { formatDate } from "@/lib/campaigns/campaigns";
import { useLoaded } from "@/lib/outbox/use-outbox";

/** Renders the estimate for the campaign; `refreshKey` changes when the campaign changed state. */
export default function EstimateCard({
  campaignId,
  refreshKey,
}: Readonly<{ campaignId: string; refreshKey: number }>) {
  const { data, error, loading } = useLoaded(
    `estimate:${campaignId}:${refreshKey}`,
    () =>
      getEstimateCampaignsCampaignIdEstimateGet({
        path: { campaign_id: campaignId },
      }),
  );
  if (loading) return <p aria-live="polite">Loading the estimate…</p>;
  if (!data) {
    return (
      <p className="notice notice-error" role="alert">
        {error ?? describeReadFailure(undefined)}
      </p>
    );
  }
  return (
    <div>
      <h3>Completion estimate</h3>
      <dl>
        <dt>First emails left to send</dt>
        <dd>{data.remaining_first_emails}</dd>
        <dt>Daily capacity</dt>
        <dd>{data.daily_capacity} emails</dd>
        <dt>First emails finish</dt>
        <dd>{formatDate(data.estimated_first_email_end)}</dd>
        <dt>Whole sequence finishes</dt>
        <dd>{formatDate(data.estimated_end_date)}</dd>
        <dt>Target date</dt>
        <dd>{formatDate(data.target_completion_date)}</dd>
      </dl>
      {data.warnings.map((code) => (
        <p key={code} className="notice notice-error" role="alert">
          {warningLabel(code)}
        </p>
      ))}
      <ul>
        {data.assumptions.map((code) => (
          <li key={code}>
            <small>{assumptionLabel(code)}</small>
          </li>
        ))}
      </ul>
    </div>
  );
}
