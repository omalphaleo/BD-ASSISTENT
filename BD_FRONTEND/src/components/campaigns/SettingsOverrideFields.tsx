"use client";

/**
 * The editable custom-sending-settings fields, shared by Create Campaign and the detail panel.
 *
 * Needed so a rep sees the same six settings (limits, window and the follow-up schedule with its
 * live day preview) and the "reason for the admin" box wherever they customise a campaign. Every
 * keystroke is checked live (T-361): an invalid input gets a red border and an error box, and the
 * parent disables its Save / Submit button from the same validation. Values are text; the server
 * re-validates and decides approval.
 */
import { RuleError, RuleWarning } from "@/components/campaigns/RuleFeedback";
import { describeCadence } from "@/lib/campaigns/cadence";
import {
  OVERRIDE_FIELDS,
  validateOverrideDraft,
  type OverrideDraft,
  type OverrideKey,
  type OverrideRuleContext,
} from "@/lib/campaigns/setting-override";

/** Six inputs, the cadence preview and the reason box; `idPrefix` keeps ids unique per screen. */
export default function SettingsOverrideFields({
  idPrefix,
  draft,
  reason = "",
  mode = "rep",
  context,
  onChange,
  onReasonChange,
}: Readonly<{
  idPrefix: string;
  draft: OverrideDraft;
  reason?: string;
  /** "admin" hides the rep's reason box and the drafting hint (an admin is correcting values). */
  mode?: "rep" | "admin";
  /** Global minimum gap, contact limit and ranges the live checks use (from the server). */
  context?: OverrideRuleContext;
  onChange: (key: OverrideKey, value: string) => void;
  onReasonChange?: (value: string) => void;
}>) {
  const rules = validateOverrideDraft(draft, context);
  return (
    <div className="settings-override-fields">
      {OVERRIDE_FIELDS.map((field) => {
        const inputId = `${idPrefix}-${field.key}`;
        const error = rules.errors[field.key];
        const describedBy = [
          field.key === "sequence_day_gaps" ? `${idPrefix}-cadence-preview` : null,
          error ? `${inputId}-error` : null,
          field.key === "max_per_hour" && rules.hourlyHint ? `${inputId}-hint` : null,
        ]
          .filter(Boolean)
          .join(" ");
        return (
          <div className="field-with-hint" key={field.key}>
            <label className="field">
              <span>{field.label}</span>
              <input
                type="text"
                id={inputId}
                className={error ? "input-invalid" : undefined}
                inputMode={field.kind === "number" ? "numeric" : undefined}
                value={draft[field.key]}
                placeholder={field.key === "sequence_day_gaps" ? "0,3,7" : undefined}
                aria-invalid={error ? true : undefined}
                aria-describedby={describedBy || undefined}
                onChange={(event) => onChange(field.key, event.target.value)}
              />
            </label>
            <RuleError id={`${inputId}-error`} message={error} />
            {field.key === "max_per_hour" && (
              <>
                {rules.hourlyHint && (
                  <p className="field-hint" id={`${inputId}-hint`} aria-live="polite">
                    {rules.hourlyHint}
                  </p>
                )}
                <RuleWarning id={`${inputId}-warning`} message={rules.hourlyWarning} />
              </>
            )}
          </div>
        );
      })}
      <p className="field-hint" id={`${idPrefix}-cadence-preview`} aria-live="polite">
        {describeCadence(draft.sequence_day_gaps)}
      </p>
      {context?.maxEmails !== undefined && context.minGapDays !== undefined && (
        <p className="field-hint" id={`${idPrefix}-global-rule`}>
          Global default: {context.maxEmails} emails per contact in 30 days, minimum{" "}
          {context.minGapDays} working {context.minGapDays === 1 ? "day" : "days"} between
          emails (set by the Admin). The schedule needs exactly as many steps as the limit
          above (3 or 4); changing the limit needs Admin approval.
        </p>
      )}
      {mode === "rep" && (
        <>
          <label className="field">
            <span>Reason for custom settings</span>
            <input
              type="text"
              id={`${idPrefix}-reason`}
              value={reason}
              maxLength={1000}
              onChange={(event) => onReasonChange?.(event.target.value)}
            />
          </label>
          <p className="field-hint">
            You can generate and review email drafts right away; Admin approval will be
            required before launching. Opt-outs and the real-sending gate are never changed
            by these settings.
          </p>
        </>
      )}
    </div>
  );
}
