"use client";

/**
 * The completion estimate of a campaign (task M5-A8).
 *
 * Needed so the rep sees when the campaign can finish under the limits before and while it runs,
 * with the server's warnings highlighted and the assumptions shown as subtle helper notes (D-083).
 */
import { formatDate } from "@/lib/campaigns/campaigns";
import {
  assumptionLabel,
  describeReadFailure,
  warningLabel,
} from "@/lib/campaigns/operation/helpers";
import { getEstimateCampaignsCampaignIdEstimateGet } from "@/lib/outbox/api";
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
  if (loading) {
    return (
      <section className="card campaign-estimate-card" aria-label="Completion estimate">
        <p aria-live="polite">Loading the estimate…</p>
      </section>
    );
  }
  if (!data) {
    return (
      <section className="card campaign-estimate-card" aria-label="Completion estimate">
        <p className="notice notice-error" role="alert">
          {error ?? describeReadFailure(undefined)}
        </p>
      </section>
    );
  }
  return (
    <section className="card campaign-estimate-card" aria-label="Completion estimate">
      <div className="campaign-card-head">
        <h3 className="campaign-card-title">Completion estimate</h3>
      </div>

      <dl className="campaign-estimate-grid">
        <div className="campaign-stat-tile">
          <dt>First emails left to send</dt>
          <dd>{data.remaining_first_emails}</dd>
        </div>
        <div className="campaign-stat-tile">
          <dt>Daily capacity</dt>
          <dd>{data.daily_capacity} emails</dd>
        </div>
        <div className="campaign-stat-tile">
          <dt>First emails finish</dt>
          <dd>{formatDate(data.estimated_first_email_end)}</dd>
        </div>
        <div className="campaign-stat-tile">
          <dt>Whole email sequence finishes</dt>
          <dd>{formatDate(data.estimated_end_date)}</dd>
        </div>
        <div className="campaign-stat-tile">
          <dt>Target date</dt>
          <dd>{formatDate(data.target_completion_date)}</dd>
        </div>
      </dl>

      {data.warnings.length > 0 && (
        <div className="campaign-estimate-warnings">
          {data.warnings.map((code) => (
            <p key={code} className="notice notice-warning" role="alert">
              {warningLabel(code)}
            </p>
          ))}
        </div>
      )}

      {data.assumptions.length > 0 && (
        <ul className="campaign-assumptions">
          {data.assumptions.map((code) => (
            <li key={code}>{assumptionLabel(code)}</li>
          ))}
        </ul>
      )}
    </section>
  );
}
