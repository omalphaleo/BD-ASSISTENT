/**
 * Plain-language preview of a follow-up cadence such as "0,3,7" (T-358).
 *
 * Needed so the admin's global form, the Create Campaign card and the comparison card all show
 * the same readable schedule ("Step 2: +3 days (Day 3)") while the rep types. Presentation only:
 * the server owns the rule (first value 0, later values at least 1, three values) and checks the
 * text again; this only spares an obvious typo and previews the days.
 */

/** Digits separated by commas, the only shape the server accepts. */
const CADENCE_FORMAT = /^\d+(,\d+)*$/;

/** A sequence has 3 or 4 steps, matching the per-contact limit in 30 days (T-362). */
const STEP_COUNTS = [3, 4];

/** The relative gaps of a cadence text, or null when it does not look like "0,3,7". */
export function parseCadence(text: string): number[] | null {
  const trimmed = text.trim();
  if (!CADENCE_FORMAT.test(trimmed)) return null;
  const gaps = trimmed.split(",").map(Number);
  if (
    !STEP_COUNTS.includes(gaps.length) ||
    gaps[0] !== 0 ||
    gaps.slice(1).some((gap) => gap < 1)
  ) {
    return null;
  }
  return gaps;
}

/** Days from launch for each step: [0, 3, 7] becomes [0, 3, 10]. */
export function cumulativeDays(gaps: readonly number[]): number[] {
  let total = 0;
  return gaps.map((gap) => (total += gap));
}

/** "Step 1: Day 0 • Step 2: +3 days (Day 3) • Step 3: +7 days (Day 10)" for a typed cadence. */
export function describeCadence(text: string): string {
  const gaps = parseCadence(text);
  if (gaps === null) {
    return "Enter three or four whole numbers separated by commas, starting with 0 (for example 0,3,7).";
  }
  const days = cumulativeDays(gaps);
  return [
    "Step 1: Day 0",
    ...gaps
      .slice(1)
      .map(
        (gap, index) =>
          `Step ${index + 2}: +${gap} ${gap === 1 ? "day" : "days"} (Day ${days[index + 1]})`,
      ),
  ].join(" • ");
}

/** "Day 0 → +3d (Day 3) → +7d (Day 10)" from the server's cumulative offsets (comparison card). */
export function describeOffsets(offsets: readonly number[]): string {
  if (offsets.length === 0) return "—";
  return offsets
    .map((day, index) =>
      index === 0 ? `Day ${day}` : `+${day - offsets[index - 1]}d (Day ${day})`,
    )
    .join(" → ");
}
