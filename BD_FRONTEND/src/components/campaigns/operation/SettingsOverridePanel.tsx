"use client";

/**
 * The custom-sending-settings card on the campaign detail screen (T-358).
 *
 * Needed so everyone sees whether a campaign runs on the global settings or on a rep's custom
 * ones, the owning rep can edit or revert them (and re-request after a rejection), and an admin
 * can compare "Global default" with "Requested override" and approve or reject with a reason.
 * Display and form only: the server checks roles, ownership, values and blocks launching until
 * an admin approves; hiding a button here is not access control.
 */
import { useCallback, useEffect, useState } from "react";

import SettingsOverrideFields from "@/components/campaigns/SettingsOverrideFields";
import {
  approveSettingsOverrideCampaignsCampaignIdSettingsOverrideApprovePost,
  deleteSettingsOverrideCampaignsCampaignIdSettingsOverrideDelete,
  getSettingsOverrideCampaignsCampaignIdSettingsOverrideGet,
  putSettingsOverrideCampaignsCampaignIdSettingsOverridePut,
  rejectSettingsOverrideCampaignsCampaignIdSettingsOverrideRejectPost,
  type SettingOverrideResponse,
} from "@/lib/campaigns/api";
import { describeOffsets } from "@/lib/campaigns/cadence";
import {
  describeOverrideFailure,
  OVERRIDE_BLOCK_TEXT,
  OVERRIDE_FIELDS,
  overrideStatusBadgeClass,
  overrideStatusLabel,
  overrideWarningText,
  toCustomSettings,
  toOverrideDraft,
  validateOverrideDraft,
  type OverrideDraft,
  type OverrideKey,
  type OverrideRuleContext,
  type OverrideStatus,
} from "@/lib/campaigns/setting-override";
import { SAVE_BLOCKED_MESSAGE } from "@/lib/campaigns/setting-rules";
import { SaveBlockedNotice } from "@/components/campaigns/RuleFeedback";

/** Campaign states in which the override can still be changed (the server decides). */
const EDITABLE = [
  "draft",
  "generating",
  "awaiting_review",
  "waiting_for_approval",
  "approved",
];

type Notice = { kind: "success" | "error"; text: string } | null;

function show(value: unknown, key: OverrideKey): string {
  return String((value as Record<string, unknown> | null)?.[key] ?? "—");
}

/**
 * One row of the comparison. A changed value tints the row, strikes the global value through and
 * shows the requested one in bold with a "Modified" tag; an unchanged row stays neutral.
 */
function CompareRow({
  label,
  global,
  requested,
}: Readonly<{ label: string; global: string; requested: string }>) {
  const modified = global !== requested;
  return (
    <tr className={modified ? "settings-compare-modified" : undefined}>
      <th scope="row">{label}</th>
      <td className={modified ? "settings-compare-old" : undefined}>
        {global}
      </td>
      <td>
        {modified ? (
          <>
            <strong className="settings-compare-new">{requested}</strong>
            <span className="settings-compare-tag">Modified</span>
          </>
        ) : (
          <span className="settings-compare-same">{requested}</span>
        )}
      </td>
    </tr>
  );
}

/** Loads the comparison and renders it for the viewer's role. `onChanged` reloads the page. */
export default function SettingsOverridePanel({
  campaignId,
  campaignStatus,
  role,
  onChanged,
}: Readonly<{
  campaignId: string;
  campaignStatus: string;
  role: string;
  onChanged: () => void;
}>) {
  const [view, setView] = useState<SettingOverrideResponse | null>(null);
  const [notice, setNotice] = useState<Notice>(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const [adminEditing, setAdminEditing] = useState(false);
  const [edits, setEdits] = useState<Partial<OverrideDraft>>({});
  const [reason, setReason] = useState("");
  const [rejectNote, setRejectNote] = useState("");

  const load = useCallback(async () => {
    try {
      const result =
        await getSettingsOverrideCampaignsCampaignIdSettingsOverrideGet({
          path: { campaign_id: campaignId },
        });
      if (result.data) setView(result.data);
    } catch {
      /* the card simply stays hidden when the comparison cannot be read */
    }
  }, [campaignId]);
  useEffect(() => {
    // Fetch on mount and whenever the campaign changes; one update when the answer arrives.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  if (!view) return null;
  const isOwnerRep = role === "rep";
  const isAdmin = role === "admin";
  const status = view.status as OverrideStatus;
  const canEdit = isOwnerRep && EDITABLE.includes(campaignStatus);
  // Nothing to show to a viewer when the campaign simply uses the defaults and cannot change.
  if (status === null && !canEdit) return null;

  async function run(
    call: () => Promise<{
      data?: SettingOverrideResponse;
      error?: unknown;
      response?: Response;
    }>,
    ok: string,
  ) {
    setBusy(true);
    setNotice(null);
    try {
      const result = await call();
      if (result.data) {
        setView(result.data);
        setNotice({ kind: "success", text: ok });
        setEditing(false);
        setAdminEditing(false);
        setEdits({});
        onChanged();
      } else {
        setNotice({
          kind: "error",
          text: describeOverrideFailure(result.response?.status, result.error),
        });
      }
    } catch {
      setNotice({
        kind: "error",
        text: describeOverrideFailure(undefined, undefined),
      });
    }
    setBusy(false);
  }

  const base = toOverrideDraft(view.custom_settings ?? view.global_settings);
  const draft: OverrideDraft = { ...base, ...edits };
  // Live checks against the server's ranges and the global minimum gap / contact limit (T-361);
  // any error disables Save / Submit for approval.
  const ruleContext: OverrideRuleContext = {
    minGapDays: view.min_gap_business_days,
    maxEmails: view.person_contact_limit,
    bounds: view.bounds,
  };
  const draftInvalid = validateOverrideDraft(draft, ruleContext).hasErrors;

  /** Approve as requested, or with the admin's changed values when the edit form is open. */
  function approveAsAdmin() {
    let body: { custom_settings?: Record<string, number | string> } = {};
    if (adminEditing) {
      const converted = toCustomSettings(draft);
      if ("error" in converted) {
        setNotice({ kind: "error", text: converted.error });
        return;
      }
      body = { custom_settings: converted.settings };
    }
    void run(
      () =>
        approveSettingsOverrideCampaignsCampaignIdSettingsOverrideApprovePost({
          path: { campaign_id: campaignId },
          body,
        }),
      adminEditing
        ? "Custom settings changed and approved."
        : "Custom settings approved.",
    );
  }

  function request() {
    const converted = toCustomSettings(draft);
    if ("error" in converted) {
      setNotice({ kind: "error", text: converted.error });
      return;
    }
    void run(
      () =>
        putSettingsOverrideCampaignsCampaignIdSettingsOverridePut({
          path: { campaign_id: campaignId },
          body: {
            custom_settings: converted.settings,
            reason: reason.trim() || null,
          },
        }),
      "Settings sent for Admin approval. You can keep reviewing drafts meanwhile.",
    );
  }

  return (
    <section
      className="card settings-override-panel"
      aria-label="Sending settings"
    >
      <div className="campaign-card-head">
        <h2 className="campaign-card-title">Sending settings</h2>
        <span className={overrideStatusBadgeClass(status)}>
          {overrideStatusLabel(status)}
        </span>
      </div>
      {notice && (
        <p
          className={`notice notice-${notice.kind}`}
          role={notice.kind === "error" ? "alert" : "status"}
        >
          {notice.text}
        </p>
      )}
      {(status === "pending_approval" || status === "rejected") && (
        <p className="notice notice-warning" role="status">
          {OVERRIDE_BLOCK_TEXT}
          {status === "rejected" && view.review_note
            ? `. Admin note: ${view.review_note}`
            : ""}
        </p>
      )}

      {status !== null && (
        <table
          className="settings-compare"
          aria-label="Global default versus requested override"
        >
          <colgroup>
            <col className="settings-compare-setting" />
            <col className="settings-compare-global" />
            <col className="settings-compare-override" />
          </colgroup>
          <thead>
            <tr>
              <th scope="col">Setting</th>
              <th scope="col">Global default</th>
              <th scope="col">Requested override</th>
            </tr>
          </thead>
          <tbody>
            {OVERRIDE_FIELDS.map((field) => (
              <CompareRow
                key={field.key}
                label={field.label}
                global={show(view.global_settings, field.key)}
                requested={show(view.custom_settings, field.key)}
              />
            ))}
            <CompareRow
              label="Schedule"
              global={describeOffsets(view.global_day_offsets)}
              requested={describeOffsets(view.custom_day_offsets ?? [])}
            />
          </tbody>
        </table>
      )}
      {view.reason && (
        <p className="settings-compare-note">Rep&apos;s note: {view.reason}</p>
      )}
      {(view.warnings ?? []).length > 0 && (
        <ul className="notice notice-warning">
          {(view.warnings ?? []).map((code) => (
            <li key={code}>{overrideWarningText(code)}</li>
          ))}
        </ul>
      )}

      {isAdmin && status === "pending_approval" && (
        <div className="settings-decision">
          {adminEditing && (
            <div className="settings-decision-edit">
              <h3 className="settings-decision-heading">
                Change the requested values
              </h3>
              <SettingsOverrideFields
                idPrefix="admin-override"
                mode="admin"
                draft={draft}
                context={ruleContext}
                onChange={(key, value) =>
                  setEdits((previous) => ({ ...previous, [key]: value }))
                }
              />
            </div>
          )}
          <div className="settings-decision-approve">
            <button
              className="button"
              type="button"
              disabled={busy || (adminEditing && draftInvalid)}
              onClick={approveAsAdmin}
            >
              {adminEditing ? "Approve with changes" : "Approve"}
            </button>
            <button
              className="button button-secondary"
              type="button"
              disabled={busy}
              onClick={() => {
                setAdminEditing(!adminEditing);
                setEdits({});
              }}
            >
              {adminEditing ? "Cancel changes" : "Edit values"}
            </button>
          </div>
          {adminEditing && draftInvalid && (
            <SaveBlockedNotice message={SAVE_BLOCKED_MESSAGE} />
          )}
          <div className="settings-decision-reject">
            <label className="field" htmlFor="reject-note">
              <span>Reason for rejecting (required)</span>
              <input
                id="reject-note"
                type="text"
                value={rejectNote}
                onChange={(e) => setRejectNote(e.target.value)}
              />
            </label>
            <button
              className="button button-danger"
              type="button"
              disabled={busy || rejectNote.trim() === ""}
              onClick={() =>
                void run(
                  () =>
                    rejectSettingsOverrideCampaignsCampaignIdSettingsOverrideRejectPost(
                      {
                        path: { campaign_id: campaignId },
                        body: { note: rejectNote.trim() },
                      },
                    ),
                  "Custom settings rejected.",
                )
              }
            >
              Reject
            </button>
          </div>
        </div>
      )}

      {canEdit && !editing && (
        <div className="row-actions">
          <button
            className="button button-secondary"
            type="button"
            disabled={busy}
            onClick={() => setEditing(true)}
          >
            {status === null ? "Customize settings" : "Edit settings"}
          </button>
          {status === "rejected" && (
            <button
              className="button"
              type="button"
              disabled={busy}
              onClick={request}
            >
              Re-request Approval
            </button>
          )}
          {status !== null && (
            <button
              className="button button-secondary"
              type="button"
              disabled={busy}
              onClick={() =>
                void run(
                  () =>
                    deleteSettingsOverrideCampaignsCampaignIdSettingsOverrideDelete(
                      {
                        path: { campaign_id: campaignId },
                      },
                    ),
                  "Reverted to the default settings.",
                )
              }
            >
              Revert to Default Settings
            </button>
          )}
        </div>
      )}
      {canEdit && editing && (
        <div>
          <SettingsOverrideFields
            idPrefix="detail-override"
            draft={draft}
            reason={reason}
            context={ruleContext}
            onChange={(key, value) =>
              setEdits((previous) => ({ ...previous, [key]: value }))
            }
            onReasonChange={setReason}
          />
          {draftInvalid && <SaveBlockedNotice message={SAVE_BLOCKED_MESSAGE} />}
          <div className="row-actions">
            <button
              className="button"
              type="button"
              disabled={busy || draftInvalid}
              onClick={request}
            >
              Send for approval
            </button>
            <button
              className="button button-secondary"
              type="button"
              onClick={() => setEditing(false)}
            >
              Cancel
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
