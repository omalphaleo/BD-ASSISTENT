/**
 * The facts of one campaign: lead counts, exclusions by reason, mailbox, sequence and target date
 * (task M4-B2).
 *
 * Needed so the wizard's review step and the detail screen show the same numbers the same way,
 * and so opted-out and other excluded leads are always visible with their reason (D-067). It
 * only shows what the server stored; the counts come from the eligibility service, never from
 * the browser.
 */
import type { CampaignResponse } from "@/lib/campaigns/api";
import {
  describeSequenceTiming,
  formatDate,
  PLANNED_NOTE,
  reasonLabel,
} from "@/lib/campaigns/campaigns";

/** Renders the counts, the exclusion breakdown and the read-only settings of a campaign. */
export default function CampaignSummary({ campaign }: Readonly<{ campaign: CampaignResponse }>) {
  return (
    <section className="card campaign-detail-card" aria-label="Campaign details">
      <div className="campaign-card-head">
        <h2 className="campaign-card-title">Campaign details</h2>
      </div>

      <dl className="campaign-meta-grid">
        <div className="campaign-meta-item">
          <dt>Selected leads</dt>
          <dd>{campaign.lead_count}</dd>
        </div>
        <div className="campaign-meta-item">
          <dt>Eligible</dt>
          <dd>{campaign.eligible_count}</dd>
        </div>
        <div className="campaign-meta-item">
          <dt>Excluded</dt>
          <dd>{campaign.excluded_count}</dd>
        </div>
        <div className="campaign-meta-item">
          <dt>Target date</dt>
          <dd>
            <span>
              {campaign.target_completion_date
                ? formatDate(campaign.target_completion_date)
                : "None"}
            </span>
            <span className="campaign-meta-note">({PLANNED_NOTE})</span>
          </dd>
        </div>
        <div className="campaign-meta-item campaign-meta-item-wide">
          <dt>Mailbox</dt>
          <dd>
            {campaign.mailbox_id
              ? "Set by an admin for this campaign"
              : "Your own mailbox (an admin may choose another one for a campaign)"}
          </dd>
        </div>
        <div className="campaign-meta-item campaign-meta-item-wide">
          <dt>Sequence</dt>
          <dd>{describeSequenceTiming(campaign.sequence_config)}</dd>
        </div>
      </dl>

      {(campaign.exclusions ?? []).length > 0 && (
        <div className="campaign-exclusions">
          <h3 className="campaign-subsection-title">Excluded leads by reason</h3>
          <div className="campaign-table-scroll">
            <table className="data-table">
              <caption className="visually-hidden">Excluded leads by reason</caption>
              <thead>
                <tr>
                  <th scope="col">Reason</th>
                  <th scope="col">Leads</th>
                </tr>
              </thead>
              <tbody>
                {(campaign.exclusions ?? []).map((item) => (
                  <tr key={item.reason}>
                    <td>{reasonLabel(item.reason)}</td>
                    <td>{item.count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
}
