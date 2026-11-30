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
    <>
      <dl className="facts">
        <dt>Selected leads</dt>
        <dd>{campaign.lead_count}</dd>
        <dt>Eligible</dt>
        <dd>{campaign.eligible_count}</dd>
        <dt>Excluded</dt>
        <dd>{campaign.excluded_count}</dd>
        <dt>Mailbox</dt>
        <dd>
          {campaign.mailbox_id
            ? "Set by an admin for this campaign"
            : "Your own mailbox (an admin may choose another one for a campaign)"}
        </dd>
        <dt>Sequence</dt>
        <dd>{describeSequenceTiming(campaign.sequence_config)}</dd>
        <dt>Target date</dt>
        <dd>
          {campaign.target_completion_date ? formatDate(campaign.target_completion_date) : "None"}{" "}
          <span className="muted">({PLANNED_NOTE})</span>
        </dd>
      </dl>

      {(campaign.exclusions ?? []).length > 0 && (
        <table className="data-table">
          <caption>Excluded leads by reason</caption>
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
      )}
    </>
  );
}
