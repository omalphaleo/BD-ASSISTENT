/**
 * Live checks of the sending limits typed into the Admin Sending limits form and the campaign
 * settings override (T-361).
 *
 * Needed so an unacceptable value (outside its range, an hourly cap the sending window cannot
 * support, a follow-up cadence tighter than the minimum gap) is flagged on every keystroke,
 * before anything is saved or sent for Admin approval. This mirrors the server's rule set
 * (BD_BACKEND/app/campaigns/setting_rules.py) so the messages match; the server stays the
 * authority and re-checks every save. The ranges come from the API (`bounds`) with the approved
 * values as a fallback.
 */

export type RuleBounds = Readonly<
  Record<string, Readonly<{ minimum: number; maximum: number }>>
>;

/** The approved ranges, used until (or unless) the API supplies its own. */
export const DEFAULT_BOUNDS: RuleBounds = {
  mailbox_daily_cap: { minimum: 1, maximum: 960 },
  mailbox_hourly_cap: { minimum: 1, maximum: 960 },
  person_contact_limit: { minimum: 3, maximum: 4 },
  min_gap_business_days: { minimum: 1, maximum: 7 },
  company_daily_cap: { minimum: 2, maximum: 5 },
  cooling_off_days: { minimum: 45, maximum: 120 },
};

const MINUTES_PER_HOUR = 60;
const MIN_WINDOW_MINUTES = 60;
const MAX_GAP_DAYS = 60;
const ALLOWED_STEP_COUNTS = [3, 4];
const TIME_FORMAT = /^([01]\d|2[0-3]):[0-5]\d$/;
const GAPS_FORMAT = /^\d+(,\d+)*$/;

/** Shown beside the Save / Submit button while any field has an error. */
export const SAVE_BLOCKED_MESSAGE =
  "Fix the highlighted setting errors above before saving or submitting for Admin approval";

/** The checked fields; each form maps its own input names onto these. */
export type RuleField =
  | "daily"
  | "hourly"
  | "contacts"
  | "minGap"
  | "company"
  | "cooling"
  | "windowStart"
  | "windowEnd"
  | "gaps";

/** Typed (text) values of the form. Optional fields are skipped when absent. */
export type RuleInput = Readonly<{
  daily: string;
  hourly: string;
  windowStart: string;
  windowEnd: string;
  gaps: string;
  company?: string;
  contacts?: string;
  minGap?: string;
  cooling?: string;
  /** Global minimum days between emails, when the form cannot change it (campaign override). */
  fixedMinGap?: number;
  /** The Admin's global emails per contact in 30 days; wording names the Admin while it applies. */
  globalMaxEmails?: number;
}>;

export type RuleResult = Readonly<{
  errors: Partial<Record<RuleField, string>>;
  /** Non-blocking: the hourly cap is too low to ever reach the daily limit. */
  hourlyWarning: string | null;
  /** Live pace guidance under the hourly input, or null until the inputs allow a calculation. */
  hourlyHint: string | null;
  hasErrors: boolean;
}>;

/** Parses a whole number typed into a field; null for anything else (empty, 1.5, -2, 1e3). */
export function parseWhole(text: string | undefined): number | null {
  const trimmed = (text ?? "").trim();
  return /^\d+$/.test(trimmed) ? Number.parseInt(trimmed, 10) : null;
}

function minutesOf(time: string): number {
  const [hours, minutes] = time.split(":");
  return Number(hours) * MINUTES_PER_HOUR + Number(minutes);
}

/** "8" for whole hours, "7.5" otherwise (the same text the server uses). */
export function hoursText(minutes: number): string {
  return minutes % MINUTES_PER_HOUR === 0
    ? String(minutes / MINUTES_PER_HOUR)
    : (minutes / MINUTES_PER_HOUR).toFixed(1);
}

/** Smallest hourly cap that can still deliver `daily` inside the window: ceil(daily / hours). */
export function gracefulHourlyCap(daily: number, minutes: number): number {
  return Math.ceil((daily * MINUTES_PER_HOUR) / minutes);
}

/** Highest allowed hourly cap: min(daily, ceil(960 / window hours)). */
export function dynamicMaxHourlyCap(
  daily: number,
  minutes: number,
  dailyCeiling: number,
): number {
  return Math.min(daily, Math.ceil((dailyCeiling * MINUTES_PER_HOUR) / minutes));
}

function rangeMessage(field: string, bound: { minimum: number; maximum: number }) {
  const { minimum: lo, maximum: hi } = bound;
  switch (field) {
    case "mailbox_daily_cap":
      return `Maximum emails per day must be between ${lo} and ${hi}.`;
    case "person_contact_limit":
      return `Must be between ${lo} and ${hi} emails per contact in 30 days.`;
    case "min_gap_business_days":
      return `Must be between ${lo} and ${hi} working days.`;
    case "company_daily_cap":
      return `Must be between ${lo} and ${hi} contacts per company per day.`;
    default:
      return `Cooling period must be between ${lo} and ${hi} days.`;
  }
}

/** The cadence problem (format, gap under the minimum, too many steps), or null when fine. */
function gapsProblem(
  text: string,
  minGap: number | null,
  maxEmails: number | null,
  countIsGlobal: boolean,
  gapIsGlobal: boolean,
): string | null {
  const trimmed = text.trim();
  if (!GAPS_FORMAT.test(trimmed))
    return "Enter whole numbers separated by commas, like 0,3,7.";
  const gaps = trimmed.split(",").map(Number);
  // The step count must equal "Maximum emails to one contact in 30 days" (3 or 4). Checked
  // before the generic 3-or-4 rule so a 5-value schedule also names the limit it must match.
  if (maxEmails !== null && gaps.length !== maxEmails) {
    const example = maxEmails === 4 ? "0,3,7,9" : "0,3,7";
    // A rep cannot change the contact limit, so name who set it.
    if (countIsGlobal)
      return `The Admin's global limit is ${maxEmails} emails per contact in 30 days, so the follow-up schedule must have exactly ${maxEmails} steps (e.g., ${example}).`;
    return `Sequence schedule must have exactly ${maxEmails} steps to match 'Maximum emails to one contact in 30 days' (e.g., ${example}).`;
  }
  if (!ALLOWED_STEP_COUNTS.includes(gaps.length))
    return "Enter 3 or 4 values, one per email, like 0,3,7.";
  if (gaps[0] !== 0) return "The first value must be 0 (step 1 goes out on launch day).";
  if (gaps.some((gap, index) => index > 0 && gap < 1))
    return "Follow-up gaps must be at least 1 day.";
  if (gaps.some((gap) => gap > MAX_GAP_DAYS))
    return `A gap must not exceed ${MAX_GAP_DAYS} days.`;
  if (minGap !== null) {
    for (let index = 1; index < gaps.length; index += 1) {
      const gap = gaps[index];
      if (gap < minGap) {
        return `Unacceptable sequence gap: Step ${index} to Step ${index + 1} has a ${gap}-day gap, which violates the ${gapIsGlobal ? "Admin's global minimum of" : "minimum"} ${minGap} days between emails to the same contact.`;
      }
    }
  }
  return null;
}

/**
 * Checks every typed value and the rules that tie them together.
 *
 * Cross-field rules run only when the fields they compare are valid, so one typo does not bury
 * the user in follow-on errors (the server behaves the same way).
 */
export function validateSendingRules(
  input: RuleInput,
  bounds: RuleBounds = DEFAULT_BOUNDS,
): RuleResult {
  const errors: Partial<Record<RuleField, string>> = {};
  const bound = (field: string) => bounds[field] ?? DEFAULT_BOUNDS[field];

  const checkRange = (
    key: RuleField,
    field: string,
    text: string | undefined,
  ): number | null => {
    if (text === undefined) return null;
    const value = parseWhole(text);
    const { minimum, maximum } = bound(field);
    if (value === null || value < minimum || value > maximum) {
      errors[key] = rangeMessage(field, bound(field));
      return null;
    }
    return value;
  };

  const daily = checkRange("daily", "mailbox_daily_cap", input.daily);
  const contacts = checkRange("contacts", "person_contact_limit", input.contacts);
  const minGap = checkRange("minGap", "min_gap_business_days", input.minGap);
  checkRange("company", "company_daily_cap", input.company);
  checkRange("cooling", "cooling_off_days", input.cooling);

  const hourly = parseWhole(input.hourly);
  if (hourly === null || hourly < bound("mailbox_hourly_cap").minimum) {
    errors.hourly = "Maximum emails per hour must be at least 1.";
  }

  for (const [key, text] of [
    ["windowStart", input.windowStart],
    ["windowEnd", input.windowEnd],
  ] as const) {
    if (!TIME_FORMAT.test(text.trim())) errors[key] = "Enter a 24-hour time written HH:MM.";
  }
  let windowMinutes: number | null = null;
  if (!errors.windowStart && !errors.windowEnd) {
    const span = minutesOf(input.windowEnd.trim()) - minutesOf(input.windowStart.trim());
    if (span < MIN_WINDOW_MINUTES) {
      errors.windowEnd =
        "The sending window must end at least 60 minutes after it starts (same day).";
    } else windowMinutes = span;
  }

  let hourlyWarning: string | null = null;
  let hourlyHint: string | null = null;
  if (daily !== null && hourly !== null && !errors.hourly) {
    const ceiling = bound("mailbox_daily_cap").maximum;
    if (hourly > daily) {
      errors.hourly = "Hourly limit must not be above the daily limit.";
    } else if (windowMinutes !== null) {
      const hours = hoursText(windowMinutes);
      const graceful = gracefulHourlyCap(daily, windowMinutes);
      const maxHourly = dynamicMaxHourlyCap(daily, windowMinutes, ceiling);
      hourlyHint = `Recommended pace for ${daily}/day over ${hours}h: ${graceful} emails/hr (max allowed: ${maxHourly}/hr).`;
      if (hourly > maxHourly) {
        errors.hourly = `Unacceptable hourly limit: With a ${hours}-hour sending window and ${ceiling}/day ceiling, the maximum allowed hourly cap is ${maxHourly}/hr.`;
      } else if (hourly < graceful) {
        const reachable = Math.floor((hourly * windowMinutes) / MINUTES_PER_HOUR);
        hourlyWarning = `At ${hourly}/hr across an ${hours}-hour window (${input.windowStart.trim()}–${input.windowEnd.trim()}), at most ${reachable} emails can send per day—your daily limit of ${daily} cannot be reached. Set hourly limit to at least ${graceful}/hr or reduce daily limit.`;
      }
    }
  }

  const effectiveMinGap = input.minGap === undefined ? (input.fixedMinGap ?? null) : minGap;
  const effectiveMaxEmails = input.contacts === undefined ? null : contacts;
  const gapsError = gapsProblem(
    input.gaps,
    effectiveMinGap,
    effectiveMaxEmails,
    effectiveMaxEmails === input.globalMaxEmails,
    input.minGap === undefined,
  );
  if (gapsError) errors.gaps = gapsError;

  return { errors, hourlyWarning, hourlyHint, hasErrors: Object.keys(errors).length > 0 };
}
