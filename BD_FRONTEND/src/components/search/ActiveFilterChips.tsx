"use client";

/**
 * The row of chips showing which filters the current results use (task M3-A3).
 *
 * Needed so a rep can see at a glance why a list looks the way it does and drop one filter with
 * one click instead of hunting through the panel. Shows only applied filters; holds no rule.
 */
import styles from "@/components/search/search.module.css";
import Button from "@/components/ui/Button";
import Chip from "@/components/ui/Chip";
import { activeChips, type FilterSet } from "@/lib/search/filters";

/**
 * Renders one removable chip per applied filter, or nothing when no filter is applied. T-260: a
 * "Clear all" text button sits next to the chips when `onClearAll` is given.
 */
export default function ActiveFilterChips({
  filters,
  onChange,
  onClearAll,
}: Readonly<{
  filters: FilterSet;
  onChange: (next: FilterSet) => void;
  onClearAll?: () => void;
}>) {
  const chips = activeChips(filters);
  if (chips.length === 0) return null;
  return (
    <div className={styles.chipsRow}>
      <ul className={styles.chips} aria-label="Active filters">
        {chips.map((chip) => (
          <li key={chip.key}>
            <Chip
              label={chip.label}
              removeLabel={`Remove filter ${chip.label}`}
              onRemove={() => onChange(chip.remove(filters))}
            />
          </li>
        ))}
      </ul>
      {onClearAll && (
        <Button variant="tertiary" size="sm" onClick={onClearAll}>
          Clear all filters
        </Button>
      )}
    </div>
  );
}
