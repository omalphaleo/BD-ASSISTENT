/**
 * Progress overview of the execution monitor: a bar and four counters.
 *
 * Needed so the rep sees how far the batch has gone (Total, Sent, Queued/Remaining, Failed)
 * without reading the table. Figures come from the server; the only arithmetic is the bar's
 * percentage, which is display only.
 */
import type { MonitorResponse } from "@/lib/monitor/api";
import { percentSent } from "@/lib/monitor/monitor";

export default function ProgressSummary({
  counts,
}: Readonly<{ counts: MonitorResponse["counts"] }>) {
  const percent = percentSent(counts.sent, counts.total);
  // Queued/Remaining covers both waiting and paused emails: everything not yet sent.
  const remaining = counts.queued + counts.held;
  return (
    <section className="card monitor-progress" aria-label="Progress">
      <div
        className="monitor-bar"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        aria-label="Emails sent"
      >
        <div className="monitor-bar-fill" style={{ width: `${percent}%` }} />
      </div>
      <p className="monitor-bar-label">{percent}% sent</p>
      <dl className="monitor-counters">
        <div>
          <dt>Total</dt>
          <dd>{counts.total}</dd>
        </div>
        <div>
          <dt>Sent</dt>
          <dd>{counts.sent}</dd>
        </div>
        <div>
          <dt>Queued / Remaining</dt>
          <dd>{remaining}</dd>
        </div>
        <div>
          <dt>Failed</dt>
          <dd>{counts.failed}</dd>
        </div>
      </dl>
    </section>
  );
}
