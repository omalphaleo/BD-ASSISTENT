"use client";

/**
 * The "Lead status" panel of the Leads search sidebar (T-238).
 *
 * Needed so BD can narrow the list to eligible leads, leads that cannot be contacted now, or
 * leads in a Running campaign, with one click. It is single-choice: picking a status replaces the
 * previous one, and "Clear" shows all leads again. The server decides which leads match (from the
 * same eligibility rules as the Status column); this panel only sets the filter value.
 */
import styles from "@/components/search/search.module.css";
import {
  LEAD_STATUS_LABELS,
  LEAD_STATUS_OPTIONS,
  setLeadStatus,
  type FilterSet,
  type LeadStatus,
} from "@/lib/search/filters";

/** Renders the three status choices and a Clear button; `onChange` applies the new filters. */
export default function LeadStatusPanel({
  filters,
  onChange,
}: Readonly<{ filters: FilterSet; onChange: (next: FilterSet) => void }>) {
  const selected: LeadStatus | null = filters.lead_status ?? null;
  return (
    <section className={styles.panel} aria-label="Lead status">
      <div className={styles.panelHead}>
        <strong>Lead status</strong>
      </div>
      <div className={styles.cardBody}>
        <div className={styles.stack} role="radiogroup" aria-label="Lead status">
          {LEAD_STATUS_OPTIONS.map((status) => (
            <label key={status}>
              <input
                type="radio"
                name="lead-status"
                value={status}
                checked={selected === status}
                onChange={() => onChange(setLeadStatus(filters, status))}
              />{" "}
              {LEAD_STATUS_LABELS[status]}
            </label>
          ))}
        </div>
        <button
          type="button"
          className={styles.secondary}
          disabled={selected === null}
          onClick={() => onChange(setLeadStatus(filters, null))}
        >
          Clear
        </button>
      </div>
    </section>
  );
}
