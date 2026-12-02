"use client";

/**
 * The filter panel of the Leads search screen (task M3-A3).
 *
 * Needed so BD can build a `FilterSet` with the control that fits each filter: collapsible
 * checkbox lists for values read from the data, term boxes for job title and company name, two
 * number boxes for annual revenue, a three-way choice for Salesforce use, and the two view toggles
 * (D-024, D-025, D-106). Changes only edit a draft; "Apply filters" hands it
 * to the screen, so a click on a checkbox does not fire a search. The server still validates
 * everything. The "Filter By" heading carries a chevron button that shows or hides the ten foldable
 * sections: Industry to Company size, Job title, Company name and Annual revenue (T-192, T-193,
 * T-195). Uses Salesforce (under its own always-open heading, T-196), the two toggles and Apply/Clear stay visible. Each section also folds
 * on its own.
 * The status-flag controls were removed from the panel (UI only); a flag filter that is
 * still applied (for example from a saved segment) keeps showing as a chip, so none is invisible.
 */
import { useState } from "react";

import CheckboxGroup from "@/components/search/CheckboxGroup";
import styles from "@/components/search/search.module.css";
import FoldSection from "@/components/search/FoldSection";
import TermInput from "@/components/search/TermInput";
import type { FilterOptionsResponse, SizeBand } from "@/lib/api/types.gen";
import type { FilterSet } from "@/lib/search/filters";
import {
  SIZE_BAND_LABELS,
  addTerm,
  listValues,
  parseRevenue,
  revenueError,
  toggleListValue,
  toggleSizeBand,
  type ListField,
} from "@/lib/search/filters";

/** Id of the folding body, so the heading button can point at it (aria-controls). */
const BODY_ID = "search-filters-body";

type OptionsKey =
  | "industries"
  | "countries"
  | "states"
  | "cities"
  | "technologies"
  | "funding_stages";

/** Value-list filters in display order: the filter field, its heading and its options list. */
const CHECKBOX_FILTERS: ReadonlyArray<{
  field: ListField;
  title: string;
  optionsKey: OptionsKey;
}> = [
  { field: "industries", title: "Industry", optionsKey: "industries" },
  { field: "countries", title: "Country", optionsKey: "countries" },
  { field: "states", title: "State", optionsKey: "states" },
  { field: "cities", title: "City", optionsKey: "cities" },
  { field: "technologies", title: "Technology", optionsKey: "technologies" },
  {
    field: "funding_stages",
    title: "Funding stage",
    optionsKey: "funding_stages",
  },
];

function asOptions(values: readonly string[]) {
  return values.map((value) => ({ value, label: value }));
}

/** Renders every filter control and the Apply and Clear buttons. */
export default function FilterPanel({
  draft,
  options,
  onChange,
  onApply,
  onClear,
  open,
  onToggleOpen,
}: Readonly<{
  /** Whether the filters are shown; owned by the screen so it survives the panel remounting. */
  open: boolean;
  onToggleOpen: () => void;
  draft: FilterSet;
  options: FilterOptionsResponse | null;
  onChange: (next: FilterSet) => void;
  onApply: (filters: FilterSet) => void;
  onClear: () => void;
}>) {
  // Revenue is typed text until Apply, so half-typed numbers such as "1." never reach the filter.
  const [revenueMin, setRevenueMin] = useState(
    draft.revenue_min?.toString() ?? "",
  );
  const [revenueMax, setRevenueMax] = useState(
    draft.revenue_max?.toString() ?? "",
  );
  const [error, setError] = useState<string | null>(null);

  function apply() {
    const problem = revenueError(revenueMin, revenueMax);
    setError(problem);
    if (problem) return;
    const min = parseRevenue(revenueMin);
    const max = parseRevenue(revenueMax);
    onApply({
      ...draft,
      revenue_min: min === "invalid" ? null : min,
      revenue_max: max === "invalid" ? null : max,
    });
  }

  const truncated = options?.truncated ?? [];

  return (
    <form
      className={styles.filterForm}
      aria-label="Search filters"
      onSubmit={(e) => {
        e.preventDefault();
        apply();
      }}
    >
      <section className={styles.panel} aria-label="Filter options">
        <button
          type="button"
          className={`${styles.panelHead} ${open ? "" : styles.panelHeadClosed}`}
          aria-expanded={open}
          aria-controls={BODY_ID}
          aria-label="Filter By"
          onClick={onToggleOpen}
        >
          <strong>Filter By</strong>
          <svg
            className={`${styles.chevron} ${open ? styles.chevronDown : ""}`}
            width="14"
            height="14"
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.75"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M6 3.5 10.5 8 6 12.5" />
          </svg>
        </button>
        {open && (
          <div id={BODY_ID}>
            {CHECKBOX_FILTERS.map(({ field, title, optionsKey }) => (
              <CheckboxGroup
                key={field}
                title={title}
                options={asOptions(options?.[optionsKey] ?? [])}
                selected={listValues(draft, field)}
                onToggle={(value) =>
                  onChange(toggleListValue(draft, field, value))
                }
                onClear={() => onChange({ ...draft, [field]: [] })}
                truncated={truncated.includes(optionsKey)}
              />
            ))}
            <CheckboxGroup
              title="Company size"
              options={(options?.size_bands ?? []).map((band) => ({
                value: band,
                label: SIZE_BAND_LABELS[band],
              }))}
              selected={draft.size_bands ?? []}
              onToggle={(value) =>
                onChange(toggleSizeBand(draft, value as SizeBand))
              }
              onClear={() => onChange({ ...draft, size_bands: [] })}
            />
            <TermInput
              label="Job title"
              terms={listValues(draft, "titles")}
              onAdd={(term) => onChange(addTerm(draft, "titles", term))}
              onRemove={(term) =>
                onChange(toggleListValue(draft, "titles", term))
              }
            />
            <TermInput
              label="Company name"
              terms={listValues(draft, "company_names")}
              onAdd={(term) => onChange(addTerm(draft, "company_names", term))}
              onRemove={(term) =>
                onChange(toggleListValue(draft, "company_names", term))
              }
            />

            <FoldSection
              title="Annual revenue"
              count={
                [revenueMin, revenueMax].filter((v) => v.trim() !== "").length
              }
            >
              <div className={styles.fieldRow}>
                <label className={styles.fieldLabel}>
                  <span>Minimum revenue</span>
                  <input
                    type="text"
                    inputMode="decimal"
                    className={styles.input}
                    value={revenueMin}
                    onChange={(e) => setRevenueMin(e.target.value)}
                  />
                </label>
                <label className={styles.fieldLabel}>
                  <span>Maximum revenue</span>
                  <input
                    type="text"
                    inputMode="decimal"
                    className={styles.input}
                    value={revenueMax}
                    onChange={(e) => setRevenueMax(e.target.value)}
                  />
                </label>
              </div>
            </FoldSection>
          </div>
        )}
      </section>

      {/* Its own card (T-197): Salesforce use, apart from the foldable Filter By card. The Eligible only and Show opted-out boxes were taken off the screen (T-207); their state and defaults live on in lib/search/filters.ts. */}
      <section className={styles.panel} aria-label="Prospect filters">
        <div className={styles.panelHead}>
          <strong>Prospects Uses Salesforce</strong>
        </div>
        <div>
          <section className={styles.section}>
            <div className={styles.sectionBody} style={{ paddingTop: 12 }}>
              <label className={styles.fieldLabel}>
                <select
                  aria-label="Uses Salesforce"
                  className={styles.select}
                  value={
                    draft.uses_salesforce === null ||
                    draft.uses_salesforce === undefined
                      ? "any"
                      : String(draft.uses_salesforce)
                  }
                  onChange={(e) =>
                    onChange({
                      ...draft,
                      uses_salesforce:
                        e.target.value === "any"
                          ? null
                          : e.target.value === "true",
                    })
                  }
                >
                  <option value="any">Any</option>
                  <option value="true">Yes</option>
                  <option value="false">No</option>
                </select>
              </label>
            </div>
          </section>
        </div>
      </section>

      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
      <div className={styles.actions}>
        <button className={styles.primary} type="submit">
          Apply filters
        </button>
        <button className={styles.secondary} type="button" onClick={onClear}>
          Clear all
        </button>
      </div>
    </form>
  );
}
