"use client";

/**
 * The filter panel of the Leads search screen (task M3-A3).
 *
 * Needed so BD can build a `FilterSet` with the control that fits each filter: collapsible
 * checkbox lists for values read from the data, term boxes for job title and company name, two
 * number boxes for annual revenue, a three-way choice for Salesforce use, and the two view toggles
 * (D-024, D-025, D-106). Changes only edit a draft; "Apply filters" hands it
 * to the screen, so a click on a checkbox does not fire a search. The server still validates
 * everything. The "Filter by" heading carries a chevron button that shows or hides the ten foldable
 * sections: Industry to Company size, Job title, Company name and Annual revenue (T-192, T-193,
 * T-195). Uses Salesforce (under its own always-open heading, T-196, renamed from "Prospects Uses Salesforce" in T-260), the two toggles and Apply/Clear stay visible. Each section also folds
 * on its own.
 * T-220: "Filter by" is a cascading menu (FilterCascade): its flyout lists the categories that have
 * options (Industry, Country, State, City, Technology, Funding stage, Company size), each opening
 * its option list in a second flyout. There is no parent-child data (a country does not own its
 * states), so the cascade has two levels only. Job title, Company name and Annual revenue have no
 * option list, so they stay as plain controls in the panel, as before.
 * T-227: those three are now rows of the same menu (after Company size); their flyout holds the
 * unchanged control. Nothing collapsible is left under "Filter by" except Uses Salesforce.
 * The status-flag controls were removed from the panel (UI only); a flag filter that is
 * still applied (for example from a saved segment) keeps showing as a chip, so none is invisible.
 */
import { useState } from "react";

import { CheckboxList } from "@/components/search/CheckboxGroup";
import FilterCascade, { type CascadeCategory } from "@/components/search/FilterCascade";
import styles from "@/components/search/search.module.css";
import TermInput from "@/components/search/TermInput";
import Button from "@/components/ui/Button";
import FilterSection from "@/components/ui/FilterSection";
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

  // The categories that have an option list, in the order the folding sections had (T-220); a
  // category whose list is empty is left out, as its folding section was.
  const categories: CascadeCategory[] = [];
  for (const { field, title, optionsKey } of CHECKBOX_FILTERS) {
    const list = options?.[optionsKey] ?? [];
    if (list.length === 0) continue;
    categories.push({
      id: field,
      title,
      selectedCount: listValues(draft, field).length,
      content: (
        <CheckboxList
          title={title}
          options={asOptions(list)}
          selected={listValues(draft, field)}
          onToggle={(value) => onChange(toggleListValue(draft, field, value))}
          onClear={() => onChange({ ...draft, [field]: [] })}
          truncated={truncated.includes(optionsKey)}
        />
      ),
    });
  }
  const sizeBands = options?.size_bands ?? [];
  if (sizeBands.length > 0) {
    categories.push({
      id: "size_bands",
      title: "Company size",
      selectedCount: (draft.size_bands ?? []).length,
      content: (
        <CheckboxList
          title="Company size"
          options={sizeBands.map((band) => ({ value: band, label: SIZE_BAND_LABELS[band] }))}
          selected={draft.size_bands ?? []}
          onToggle={(value) => onChange(toggleSizeBand(draft, value as SizeBand))}
          onClear={() => onChange({ ...draft, size_bands: [] })}
        />
      ),
    });
  }

  // T-227: the free-text and range filters have no option list, but they are categories of the same
  // menu; their flyout holds the same control as before (the row already names it).
  categories.push(
    {
      id: "titles",
      title: "Job title",
      selectedCount: listValues(draft, "titles").length,
      content: (
        <TermInput
          bare
          label="Job title"
          placeholder="e.g. Sales Manager"
          terms={listValues(draft, "titles")}
          onAdd={(term) => onChange(addTerm(draft, "titles", term))}
          onRemove={(term) => onChange(toggleListValue(draft, "titles", term))}
        />
      ),
    },
    {
      id: "company_names",
      title: "Company name",
      selectedCount: listValues(draft, "company_names").length,
      content: (
        <TermInput
          bare
          label="Company name"
          placeholder="e.g. Infosys"
          terms={listValues(draft, "company_names")}
          onAdd={(term) => onChange(addTerm(draft, "company_names", term))}
          onRemove={(term) => onChange(toggleListValue(draft, "company_names", term))}
        />
      ),
    },
    {
      id: "revenue",
      title: "Annual revenue",
      selectedCount: [revenueMin, revenueMax].filter((v) => v.trim() !== "").length,
      content: (
        <div className={`${styles.fieldRow} ${styles.flyoutBody}`}>
          <label className={styles.fieldLabel}>
            <span>Minimum revenue</span>
            <input
              type="text"
              inputMode="decimal"
              className={styles.input}
              value={revenueMin}
              onChange={(e) => setRevenueMin(e.target.value)}
              onKeyDown={(e) => e.key === "Escape" && setRevenueMin("")}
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
              onKeyDown={(e) => e.key === "Escape" && setRevenueMax("")}
            />
          </label>
        </div>
      ),
    },
  );

  return (
    <form
      className={styles.filterForm}
      aria-label="Search filters"
      onSubmit={(e) => {
        e.preventDefault();
        apply();
      }}
    >
      {/* The cascading menu: categories with options open their lists in flyouts (or an accordion). */}
      <section className={styles.cascadeBox} aria-label="Filter options">
        <FilterCascade label="Filter by" open={open} onToggleOpen={onToggleOpen} categories={categories} bodyId={BODY_ID} />
      </section>

      {/* Its own card (T-197): Salesforce use, apart from the foldable Filter by card. The Eligible only and Show opted-out boxes were taken off the screen (T-207); their state and defaults live on in lib/search/filters.ts. */}
      <FilterSection inline title="Uses Salesforce" regionLabel="Prospect filters">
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
      </FilterSection>

      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
      <div className={styles.actions}>
        <Button variant="primary" type="submit" className={styles.applyButton}>
          <svg
            className={styles.buttonIcon}
            width="16"
            height="16"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M4 5h16l-6 7.5V19l-4-2v-4.5L4 5Z" />
          </svg>
          Apply filters
        </Button>
        <Button variant="secondary" onClick={onClear} className={styles.clearButton}>
          Clear all
        </Button>
      </div>
    </form>
  );
}
