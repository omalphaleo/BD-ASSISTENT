"use client";

/**
 * The editable custom-sending-settings fields, shared by Create Campaign and the detail panel.
 *
 * Needed so a rep sees the same six settings (limits, window and the follow-up schedule with its
 * live day preview) and the "reason for the admin" box wherever they customise a campaign.
 * Controlled and display-only: values are text, the server validates them and decides approval.
 */
import { describeCadence } from "@/lib/campaigns/cadence";
import {
  OVERRIDE_FIELDS,
  type OverrideDraft,
  type OverrideKey,
} from "@/lib/campaigns/setting-override";

/** Six inputs, the cadence preview and the reason box; `idPrefix` keeps ids unique per screen. */
export default function SettingsOverrideFields({
  idPrefix,
  draft,
  reason = "",
  mode = "rep",
  onChange,
  onReasonChange,
}: Readonly<{
  idPrefix: string;
  draft: OverrideDraft;
  reason?: string;
  /** "admin" hides the rep's reason box and the drafting hint (an admin is correcting values). */
  mode?: "rep" | "admin";
  onChange: (key: OverrideKey, value: string) => void;
  onReasonChange?: (value: string) => void;
}>) {
  return (
    <div className="settings-override-fields">
      {OVERRIDE_FIELDS.map((field) => (
        <label className="field" key={field.key}>
          <span>{field.label}</span>
          <input
            type="text"
            id={`${idPrefix}-${field.key}`}
            inputMode={field.kind === "number" ? "numeric" : undefined}
            value={draft[field.key]}
            placeholder={
              field.key === "sequence_day_gaps" ? "0,3,7" : undefined
            }
            aria-describedby={
              field.key === "sequence_day_gaps"
                ? `${idPrefix}-cadence-preview`
                : undefined
            }
            onChange={(event) => onChange(field.key, event.target.value)}
          />
        </label>
      ))}
      <p
        className="field-hint"
        id={`${idPrefix}-cadence-preview`}
        aria-live="polite"
      >
        {describeCadence(draft.sequence_day_gaps)}
      </p>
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
            You can generate and review email drafts right away; Admin approval
            will be required before launching. Opt-outs and the real-sending
            gate are never changed by these settings.
          </p>
        </>
      )}
    </div>
  );
}
