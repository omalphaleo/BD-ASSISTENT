/**
 * Display helpers and form conversion for a campaign's custom sending settings (T-358).
 *
 * Needed so the Create Campaign card, the campaign detail panel and the admin comparison share
 * one set of labels, one status vocabulary and one way to turn typed text into the request. No
 * business rule lives here: the server validates every value, decides who may change or approve
 * an override, and blocks launching until it is approved. This only collects and words things;
 * the live range checks come from setting-rules.ts, which mirrors the server's rule set.
 */
import {
  validateSendingRules,
  type RuleBounds,
  type RuleField,
} from "@/lib/campaigns/setting-rules";

/** The override's status as the server sends it; null means "global settings". */
export type OverrideStatus =
  "pending_approval" | "approved" | "rejected" | null | undefined;

/** The seven settings a rep may customise, in the order the form shows them. */
export const OVERRIDE_FIELDS = [
  { key: "max_per_day", label: "Maximum emails per day", kind: "number" },
  { key: "max_per_hour", label: "Maximum emails per hour", kind: "number" },
  {
    key: "max_people_per_company_per_day",
    label: "Maximum contacts per company per day",
    kind: "number",
  },
  {
    key: "send_window_start",
    label: "Daily sending start (HH:MM)",
    kind: "text",
  },
  { key: "send_window_end", label: "Daily sending end (HH:MM)", kind: "text" },
  {
    key: "max_emails_per_contact_30d",
    label: "Maximum emails to one contact in 30 days",
    kind: "number",
  },
  {
    key: "sequence_day_gaps",
    label: "Follow-up schedule (days)",
    kind: "text",
  },
] as const;

export type OverrideKey = (typeof OVERRIDE_FIELDS)[number]["key"];

/** Values of the inputs, all as text so a half-typed number never breaks the form. */
export type OverrideDraft = Record<OverrideKey, string>;

/** Badge text of each status (null = defaults). */
export function overrideStatusLabel(status: OverrideStatus): string {
  switch (status) {
    case "pending_approval":
      return "Pending Admin Approval";
    case "approved":
      return "Custom Settings Approved";
    case "rejected":
      return "Override Rejected";
    default:
      return "Default Settings";
  }
}

/** CSS class of the badge, reusing the existing badge colours. */
export function overrideStatusBadgeClass(status: OverrideStatus): string {
  switch (status) {
    case "pending_approval":
      return "badge badge-warn";
    case "approved":
      return "badge badge-ok";
    case "rejected":
      return "badge badge-danger";
    default:
      return "badge";
  }
}

/** True while launching must wait: pending or rejected custom settings (the server also blocks). */
export function isLaunchBlockedByOverride(status: OverrideStatus): boolean {
  return status === "pending_approval" || status === "rejected";
}

/** The banner shown instead of an enabled Start button. */
export const OVERRIDE_BLOCK_TEXT =
  "Waiting for Admin approval on custom campaign settings";

/** Turns the server's values (numbers and text) into the text the inputs show. */
export function toOverrideDraft(
  values: Readonly<Record<string, unknown>>,
): OverrideDraft {
  const draft = {} as OverrideDraft;
  for (const field of OVERRIDE_FIELDS)
    draft[field.key] = String(values[field.key] ?? "");
  return draft;
}

/**
 * The request body for the typed values, or an error sentence when a number field is not a whole
 * number. Ranges and the cadence rule are the server's job.
 */
export function toCustomSettings(
  draft: OverrideDraft,
): { settings: Record<string, number | string> } | { error: string } {
  const settings: Record<string, number | string> = {};
  for (const field of OVERRIDE_FIELDS) {
    const text = draft[field.key].trim();
    if (field.kind === "number") {
      if (!/^\d+$/.test(text))
        return { error: `${field.label}: enter a whole number.` };
      settings[field.key] = Number.parseInt(text, 10);
    } else {
      settings[field.key] = text;
    }
  }
  return { settings };
}

/** Each override input and the rule field it is checked as (T-361). */
const RULE_FIELD_OF: Record<OverrideKey, RuleField> = {
  max_per_day: "daily",
  max_per_hour: "hourly",
  max_people_per_company_per_day: "company",
  send_window_start: "windowStart",
  send_window_end: "windowEnd",
  max_emails_per_contact_30d: "contacts",
  sequence_day_gaps: "gaps",
};

/** The global values an override is checked against, as the server reports them. */
export type OverrideRuleContext = Readonly<{
  /** Global minimum days between emails (not overridable here, so it limits the cadence). */
  minGapDays?: number;
  /** Global emails per contact in 30 days (caps the cadence length). */
  maxEmails?: number;
  bounds?: RuleBounds;
}>;

/** What the override form shows live: a message per input key, hints and the blocking flag. */
export type OverrideValidation = Readonly<{
  errors: Partial<Record<OverrideKey, string>>;
  hourlyWarning: string | null;
  hourlyHint: string | null;
  hasErrors: boolean;
}>;

/** Live check of the typed override values; the server re-checks everything on save. */
export function validateOverrideDraft(
  draft: OverrideDraft,
  context: OverrideRuleContext = {},
): OverrideValidation {
  const result = validateSendingRules(
    {
      daily: draft.max_per_day,
      hourly: draft.max_per_hour,
      company: draft.max_people_per_company_per_day,
      windowStart: draft.send_window_start,
      windowEnd: draft.send_window_end,
      contacts: draft.max_emails_per_contact_30d,
      gaps: draft.sequence_day_gaps,
      fixedMinGap: context.minGapDays,
      globalMaxEmails: context.maxEmails,
    },
    context.bounds,
  );
  const errors: Partial<Record<OverrideKey, string>> = {};
  for (const field of OVERRIDE_FIELDS) {
    const message = result.errors[RULE_FIELD_OF[field.key]];
    if (message) errors[field.key] = message;
  }
  return { ...result, errors };
}

/** Readable texts of the server's conflict warnings for a requested override. */
const WARNING_TEXT: Record<string, string> = {
  daily_cap_unreachable_with_hourly_cap_and_window:
    "The hourly limit and sending window cannot reach the daily limit.",
};

/** The text of a warning code, or the code itself when this build does not know it. */
export function overrideWarningText(code: string): string {
  return WARNING_TEXT[code] ?? code;
}

type FailureBody = { code?: unknown; problems?: unknown };

/** Plain-language text for a refused or failed override call, with the server's rule texts. */
export function describeOverrideFailure(
  status: number | undefined,
  error: unknown,
): string {
  if (status === undefined)
    return "Cannot reach the server. Please try again later.";
  if (status === 401 || status === 403)
    return "You are not allowed to do this.";
  if (status === 404) return "This campaign was not found.";
  const body = (
    typeof error === "object" && error !== null ? error : {}
  ) as FailureBody;
  if (status === 422) {
    const problems = Array.isArray(body.problems)
      ? body.problems.filter((item): item is string => typeof item === "string")
      : [];
    return problems.length > 0
      ? `Some settings are not valid: ${problems.join("; ")}.`
      : "Some settings are not valid. Check the values and try again.";
  }
  if (status === 409) {
    return "The settings cannot change in this state. Reload the page to see the current state.";
  }
  return "Something went wrong. Please try again.";
}
