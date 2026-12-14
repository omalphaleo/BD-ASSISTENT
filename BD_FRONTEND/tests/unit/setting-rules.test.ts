/**
 * Tests for the live sending-limit rules (T-361).
 *
 * Needed so the ranges, the window-dependent hourly ceiling and the cadence-versus-minimum-gap
 * check stay identical to the server's rule set (BD_BACKEND/app/campaigns/setting_rules.py).
 * Pure functions only; the server remains the authority on every save.
 */
import { describe, expect, it } from "vitest";

import {
  dynamicMaxHourlyCap,
  gracefulHourlyCap,
  validateSendingRules,
  type RuleInput,
} from "@/lib/campaigns/setting-rules";
import {
  toOverrideDraft,
  validateOverrideDraft,
} from "@/lib/campaigns/setting-override";

const VALID: RuleInput = {
  daily: "30",
  hourly: "8",
  contacts: "3",
  minGap: "1",
  company: "2",
  cooling: "90",
  windowStart: "09:00",
  windowEnd: "17:00",
  gaps: "0,3,7",
};

const check = (changes: Partial<RuleInput>) =>
  validateSendingRules({ ...VALID, ...changes });

describe("range bounds", () => {
  it("accepts the defaults", () => {
    expect(check({}).hasErrors).toBe(false);
  });

  it.each([
    ["daily", "1", "960", "Maximum emails per day must be between 1 and 960."],
    ["contacts", "3", "4", "Must be between 3 and 4 emails per contact in 30 days."],
    ["minGap", "1", "7", "Must be between 1 and 7 working days."],
    ["company", "2", "5", "Must be between 2 and 5 contacts per company per day."],
    ["cooling", "45", "120", "Cooling period must be between 45 and 120 days."],
  ] as const)("%s: both ends pass, one outside fails", (field, low, high, message) => {
    // A quiet baseline so only the range under test can fail.
    const quiet = { hourly: "1", gaps: "0,7,7" };
    expect(check({ ...quiet, [field]: low }).errors[field]).toBeUndefined();
    expect(check({ ...quiet, [field]: high }).errors[field]).toBeUndefined();
    expect(check({ ...quiet, [field]: String(Number(low) - 1) }).errors[field]).toBe(message);
    expect(check({ ...quiet, [field]: String(Number(high) + 1) }).errors[field]).toBe(message);
  });

  it("rejects empty, decimal and signed values", () => {
    for (const bad of ["", "1.5", "-3", "abc"])
      expect(check({ daily: bad }).errors.daily).toBeDefined();
  });
});

describe("hourly cap and sending window", () => {
  it("computes the graceful and dynamic caps", () => {
    expect(gracefulHourlyCap(960, 480)).toBe(120);
    expect(gracefulHourlyCap(30, 480)).toBe(4);
    expect(dynamicMaxHourlyCap(960, 480, 960)).toBe(120);
    expect(dynamicMaxHourlyCap(30, 480, 960)).toBe(30);
    expect(dynamicMaxHourlyCap(960, 60, 960)).toBe(960);
  });

  it("shows the recommended pace as a hint", () => {
    expect(check({ daily: "960", hourly: "120" }).hourlyHint).toBe(
      "Recommended pace for 960/day over 8h: 120 emails/hr (max allowed: 120/hr).",
    );
  });

  it("blocks an hourly cap above the dynamic ceiling and allows the ceiling itself", () => {
    expect(check({ daily: "960", hourly: "120" }).errors.hourly).toBeUndefined();
    expect(check({ daily: "960", hourly: "121" }).errors.hourly).toBe(
      "Unacceptable hourly limit: With a 8-hour sending window and 960/day ceiling, the maximum allowed hourly cap is 120/hr.",
    );
  });

  it("blocks an hourly cap above the daily cap", () => {
    expect(check({ daily: "5", hourly: "6" }).errors.hourly).toBe(
      "Hourly limit must not be above the daily limit.",
    );
  });

  it("warns (without blocking) when the hourly cap cannot reach the daily limit", () => {
    const result = check({ daily: "100", hourly: "8" });
    expect(result.hasErrors).toBe(false);
    expect(result.hourlyWarning).toBe(
      "At 8/hr across an 8-hour window (09:00–17:00), at most 64 emails can send per day—your daily limit of 100 cannot be reached. Set hourly limit to at least 13/hr or reduce daily limit.",
    );
  });

  it("recalculates when the window changes", () => {
    expect(check({ daily: "960", hourly: "200", windowEnd: "10:00" }).errors.hourly).toBeUndefined();
    expect(check({ daily: "960", hourly: "200" }).errors.hourly).toBeDefined();
  });

  it("requires HH:MM times and a window of at least 60 minutes", () => {
    expect(check({ windowStart: "9:00" }).errors.windowStart).toBeDefined();
    expect(check({ windowEnd: "24:00" }).errors.windowEnd).toBeDefined();
    expect(check({ windowEnd: "09:59" }).errors.windowEnd).toBeDefined();
    expect(check({ windowStart: "17:00", windowEnd: "09:00" }).errors.windowEnd).toBeDefined();
    expect(check({ windowEnd: "10:00", hourly: "8" }).errors.windowEnd).toBeUndefined();
  });
});

describe("sequence follow-up schedule", () => {
  it("flags a gap under the minimum days between emails", () => {
    expect(check({ gaps: "0,1,3", minGap: "3" }).errors.gaps).toBe(
      "Unacceptable sequence gap: Step 1 to Step 2 has a 1-day gap, which violates the minimum 3 days between emails to the same contact.",
    );
  });

  it("re-checks when only the minimum gap changes", () => {
    expect(check({ gaps: "0,3,7", minGap: "3" }).errors.gaps).toBeUndefined();
    expect(check({ gaps: "0,3,7", minGap: "4" }).errors.gaps).toContain("Step 1 to Step 2");
  });

  it("requires the step count to match the per-contact limit (3 or 4)", () => {
    expect(check({ contacts: "4", gaps: "0,3,7,9" }).errors.gaps).toBeUndefined();
    for (const bad of ["0,3,7", "0,3,7,9,12"])
      expect(check({ contacts: "4", gaps: bad }).errors.gaps).toBe(
        "Sequence schedule must have exactly 4 steps to match 'Maximum emails to one contact in 30 days' (e.g., 0,3,7,9).",
      );
    expect(check({ contacts: "3", gaps: "0,3,7" }).errors.gaps).toBeUndefined();
    expect(check({ contacts: "3", gaps: "0,3,7,9" }).errors.gaps).toBe(
      "Sequence schedule must have exactly 3 steps to match 'Maximum emails to one contact in 30 days' (e.g., 0,3,7).",
    );
  });

  it("checks every wait of a 4-step schedule against the minimum gap", () => {
    expect(check({ contacts: "4", minGap: "3", gaps: "0,3,7,2" }).errors.gaps).toContain(
      "Step 3 to Step 4 has a 2-day gap",
    );
  });

  it("rejects malformed cadences", () => {
    for (const bad of ["1,3,7", "0,3", "0,3,7,9", "0,0,7", "a,b", ""])
      expect(check({ gaps: bad }).errors.gaps).toBeDefined();
  });

  it("uses the fixed global minimum gap when the form cannot change it", () => {
    const rules = validateSendingRules({
      daily: "30",
      hourly: "8",
      windowStart: "09:00",
      windowEnd: "17:00",
      gaps: "0,2,5",
      fixedMinGap: 3,
      contacts: "3",
      globalMaxEmails: 3,
    });
    expect(rules.errors.gaps).toContain("Step 1 to Step 2 has a 2-day gap");
  });
});

describe("override draft", () => {
  const draft = toOverrideDraft({
    max_per_day: 30,
    max_per_hour: 8,
    max_people_per_company_per_day: 2,
    send_window_start: "09:00",
    send_window_end: "17:00",
    max_emails_per_contact_30d: 3,
    sequence_day_gaps: "0,3,7",
  });

  it("maps errors back to the override input keys", () => {
    const result = validateOverrideDraft(
      { ...draft, max_per_day: "961", max_people_per_company_per_day: "9" },
      { minGapDays: 1, maxEmails: 3 },
    );
    expect(result.hasErrors).toBe(true);
    expect(result.errors.max_per_day).toBe("Maximum emails per day must be between 1 and 960.");
    expect(result.errors.max_people_per_company_per_day).toBe(
      "Must be between 2 and 5 contacts per company per day.",
    );
  });

  it("accepts a rep-raised limit of 4 with a 4-step schedule and refuses 2 or 5", () => {
    const four = { ...draft, max_emails_per_contact_30d: "4", sequence_day_gaps: "0,3,7,9" };
    expect(validateOverrideDraft(four, { minGapDays: 1, maxEmails: 3 }).hasErrors).toBe(false);
    const mismatch = validateOverrideDraft(
      { ...four, sequence_day_gaps: "0,3,7" },
      { minGapDays: 1, maxEmails: 3 },
    );
    expect(mismatch.errors.sequence_day_gaps).toContain("exactly 4 steps");
    for (const bad of ["2", "5"])
      expect(
        validateOverrideDraft(
          { ...draft, max_emails_per_contact_30d: bad },
          { minGapDays: 1, maxEmails: 3 },
        ).errors.max_emails_per_contact_30d,
      ).toBe("Must be between 3 and 4 emails per contact in 30 days.");
  });

  it("checks the cadence against the global minimum gap", () => {
    const result = validateOverrideDraft(
      { ...draft, sequence_day_gaps: "0,1,4" },
      { minGapDays: 2, maxEmails: 3 },
    );
    expect(result.errors.sequence_day_gaps).toContain("Step 1 to Step 2 has a 1-day gap");
  });

  it("names the Admin's global limit when the step count does not match", () => {
    const three = validateOverrideDraft(
      { ...draft, sequence_day_gaps: "0,3,7,9" },
      { minGapDays: 1, maxEmails: 3 },
    );
    expect(three.errors.sequence_day_gaps).toBe(
      "The Admin's global limit is 3 emails per contact in 30 days, so the follow-up schedule must have exactly 3 steps (e.g., 0,3,7).",
    );
    // The schedule is compared with the draft's own contact limit, so a global limit of 4
    // only applies once the draft carries 4 too.
    const four = { minGapDays: 1, maxEmails: 4 };
    const fourDraft = { ...draft, max_emails_per_contact_30d: "4" };
    expect(
      validateOverrideDraft({ ...fourDraft, sequence_day_gaps: "0,3,7,9" }, four).hasErrors,
    ).toBe(false);
    expect(
      validateOverrideDraft({ ...fourDraft, sequence_day_gaps: "0,3,7" }, four).errors
        .sequence_day_gaps,
    ).toContain("exactly 4 steps");
  });

  it("passes the untouched defaults", () => {
    expect(validateOverrideDraft(draft, { minGapDays: 1, maxEmails: 3 }).hasErrors).toBe(false);
  });
});
