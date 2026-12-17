"use client";

/**
 * The campaign creation wizard (task M4-B2): leads, then review and submit.
 *
 * Needed so a rep can turn a saved segment into a campaign. Step 1 collects the name, the
 * segment and an optional target date and creates a draft; step 2 shows what the server stored
 * (lead counts and exclusions by reason from the eligibility service, the mailbox, the
 * sequence timing, the target date marked "planned") and submits it for drafting. Leaving
 * after step 1 keeps a draft that appears in the list. The screen holds no rule: the server
 * checks the role, the segment, the date and that at least one lead is eligible. When the rep
 * came from "Add to campaign" on the Leads page, step 1 shows that selection (lib/campaigns/
 * handoff) instead of the segment list. The request names exactly one lead source: the ticked
 * ids when rows were ticked, the filters for "select all matching", or the saved segment.
 * A rep may hold several connected mailboxes: step 1 lists their own and, once the draft exists,
 * assigns the chosen one to it (required when there are two or more). Only mailboxes the server
 * offers (approved ones, M7-B1) are listed; when none is, a hint explains why and links to My
 * mailboxes (M7-B7). The server still enforces approval; the hint is only an explanation.
 */
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import CampaignSummary from "@/components/campaigns/CampaignSummary";
import SegmentPicker from "@/components/campaigns/SegmentPicker";
import SettingsOverrideFields from "@/components/campaigns/SettingsOverrideFields";
import {
  assignCampaignMailboxCampaignsCampaignIdMailboxPut,
  createCampaignCampaignsPost,
  listOwnMailboxesSendingOwnMailboxesGet,
  listCampaignsCampaignsGet,
  submitCampaignCampaignsCampaignIdSubmitPost,
  type CampaignResponse,
  type OwnMailboxResponse,
} from "@/lib/campaigns/api";
import {
  describeCampaignFailure,
  isDuplicateName,
  isValidName,
  MAX_CAMPAIGN_NAME_LENGTH,
  openDatePicker,
  PLANNED_NOTE,
  targetDateError,
} from "@/lib/campaigns/campaigns";
import { clearHandoff, readHandoff, type CampaignHandoff } from "@/lib/campaigns/handoff";
import { mailboxHint, type MailboxHint } from "@/lib/campaigns/mailbox-hint";
import {
  describeOverrideFailure,
  toCustomSettings,
  validateOverrideDraft,
  type OverrideDraft,
} from "@/lib/campaigns/setting-override";
import { SAVE_BLOCKED_MESSAGE } from "@/lib/campaigns/setting-rules";
import { useSendingDefaults } from "@/lib/campaigns/use-sending-defaults";
import Button from "@/components/ui/Button";
import PageHeader from "@/components/ui/PageHeader";
import Select from "@/components/ui/Select";
import TextField from "@/components/ui/TextField";

/** Renders step 1 (leads) until a draft exists, then step 2 (review and submit). */
export default function CampaignWizard() {
  const router = useRouter();
  const [name, setName] = useState("");
  const [existingCampaignNames, setExistingCampaignNames] = useState<string[]>([]);
  const [segmentId, setSegmentId] = useState("");
  const [targetDate, setTargetDate] = useState("");
  const [draft, setDraft] = useState<CampaignResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  // "Required" is only shown once the rep has left the field, so a fresh form is not red (T-239).
  const [nameTouched, setNameTouched] = useState(false);
  const isDuplicate = isDuplicateName(name, existingCampaignNames);
  const nameError =
    name.trim() === ""
      ? "Campaign name is required."
      : isDuplicate
        ? `A campaign with the name '${name.trim()}' already exists. Please choose a unique campaign name.`
        : null;
  const showNameError = nameError !== null && (isDuplicate || nameTouched);

  useEffect(() => {
    void listCampaignsCampaignsGet().then((result) => {
      if (result.data) setExistingCampaignNames(result.data.items.map((campaign) => campaign.name));
    });
  }, []);
  const [busy, setBusy] = useState(false);
  // The selection passed from the Leads page, if any (read after mount: storage is browser-only).
  const [handoff, setHandoff] = useState<CampaignHandoff | null>(null);
  useEffect(() => {
    // sessionStorage exists only in the browser, so it is read after mount (reading it while
    // rendering would differ from the server's HTML); one update, no loop.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setHandoff(readHandoff());
  }, []);

  // The rep's own connected mailboxes (one rep may hold several) and the one chosen to send.
  const [ownMailboxes, setOwnMailboxes] = useState<OwnMailboxResponse[] | null>(null);
  const [mailboxId, setMailboxId] = useState("");
  // Why no mailbox is selectable (pending, rejected, revoked or none connected); used only
  // while the server offers no mailbox.
  const [noMailboxHint, setNoMailboxHint] = useState<MailboxHint>(() => mailboxHint([]));
  useEffect(() => {
    let cancelled = false;
    /** Fetches the rep's other mailboxes only to word the hint; a failure gives the generic one. */
    async function explainEmptyList(): Promise<MailboxHint> {
      try {
        const all = await listOwnMailboxesSendingOwnMailboxesGet({ query: { include_unapproved: true } });
        return mailboxHint(all.data?.items ?? []);
      } catch {
        return mailboxHint([]);
      }
    }
    listOwnMailboxesSendingOwnMailboxesGet()
      .then(async (result) => {
        if (cancelled) return;
        const items = result.data?.items ?? [];
        // A single mailbox is the obvious sender; with several the rep must choose explicitly.
        if (items.length === 1) setMailboxId(items[0].id);
        // Nothing selectable: ask why before showing the list, so the note never flashes generic.
        if (items.length === 0) {
          const hint = await explainEmptyList();
          if (cancelled) return;
          setNoMailboxHint(hint);
        }
        setOwnMailboxes(items);
      })
      .catch(() => {
        if (!cancelled) setOwnMailboxes([]);
      });
    return () => {
      cancelled = true;
    };
  }, []);
  // With two or more mailboxes the server cannot guess the sender, so a choice is required.
  const needsMailboxChoice = (ownMailboxes?.length ?? 0) > 1 && mailboxId === "";

  // Optional per-campaign sending settings (T-358): off means the global settings, with no
  // admin approval. The values start from the global ones and the rep edits them as text.
  const defaults = useSendingDefaults();
  const [customize, setCustomize] = useState(false);
  const [overrideEdits, setOverrideEdits] = useState<Partial<OverrideDraft>>({});
  const [overrideReason, setOverrideReason] = useState("");
  const overrideDraft: OverrideDraft | null = defaults.draft && { ...defaults.draft, ...overrideEdits };
  const customizeReady = !customize || overrideDraft !== null;
  // Live range and cross-field checks of the custom settings (T-361); any error blocks creating.
  const overrideInvalid =
    customize &&
    overrideDraft !== null &&
    validateOverrideDraft(overrideDraft, defaults.context ?? undefined).hasErrors;

  const dateError = targetDateError(targetDate);
  // Why the submit button is disabled, shown beside it so the cause is visible when scrolled
  // down; only the field errors the rep can fix by editing are explained here.
  const disabledReason = isDuplicate
    ? "Fix the duplicate campaign name above to continue."
    : dateError
      ? "Fix the target date above to continue."
      : overrideInvalid
        ? SAVE_BLOCKED_MESSAGE
        : null;
  const canCreate =
    customizeReady &&
    !overrideInvalid &&
    isValidName(name) &&
    !nameError &&
    (handoff !== null || segmentId !== "") &&
    dateError === null &&
    !needsMailboxChoice &&
    !busy;

  /** The one lead source of the request (the server refuses a request that names two). */
  function leadSource() {
    if (handoff === null) return { segment_id: segmentId };
    return handoff.personIds === null
      ? { filters: handoff.filters }
      : { person_ids: handoff.personIds };
  }

  /**
   * Assigns the chosen mailbox to the new draft. The draft already exists, so a refusal keeps
   * it (it appears in the list) and tells the rep the mailbox was not set; the server decides
   * whether the mailbox is theirs and active.
   */
  async function withChosenMailbox(created: CampaignResponse): Promise<CampaignResponse> {
    if (mailboxId === "") return created;
    try {
      const result = await assignCampaignMailboxCampaignsCampaignIdMailboxPut({
        path: { campaign_id: created.id },
        body: { mailbox_id: mailboxId },
      });
      if (result.data) return { ...created, mailbox_id: result.data.mailbox_id };
      setError(
        `The draft is saved, but the mailbox was not set. ${describeCampaignFailure(result.response?.status, result.error)}`,
      );
    } catch {
      setError(`The draft is saved, but the mailbox was not set. ${describeCampaignFailure(undefined)}`);
    }
    return created;
  }

  async function createDraft(event: FormEvent) {
    event.preventDefault();
    setError(null);
    let customBody = {};
    if (customize && overrideDraft) {
      const converted = toCustomSettings(overrideDraft);
      if ("error" in converted) {
        setError(converted.error);
        return;
      }
      customBody = {
        custom_settings: converted.settings,
        setting_override_reason: overrideReason.trim() === "" ? null : overrideReason.trim(),
      };
    }
    setBusy(true);
    try {
      const result = await createCampaignCampaignsPost({
        body: {
          name: name.trim(),
          ...leadSource(),
          target_completion_date: targetDate === "" ? null : targetDate,
          ...customBody,
        },
      });
      if (result.data) {
        clearHandoff(); // the draft now holds the leads; a reload must not reuse the selection
        setDraft(await withChosenMailbox(result.data));
      } else if (customize && result.response?.status === 422) {
        // A 422 with custom settings usually names the broken setting; show the server's rules.
        setError(describeOverrideFailure(422, result.error));
      } else if (result.response?.status === 409 || result.response?.status === 422) {
        const detail =
          typeof result.error === "object" && result.error !== null && "detail" in result.error
            ? String((result.error as { detail: unknown }).detail)
            : null;
        setError(detail ?? describeCampaignFailure(result.response?.status, result.error));
      } else setError(describeCampaignFailure(result.response?.status, result.error));
    } catch {
      setError(describeCampaignFailure(undefined));
    }
    setBusy(false);
  }

  async function submit(campaign: CampaignResponse) {
    setBusy(true);
    setError(null);
    try {
      const result = await submitCampaignCampaignsCampaignIdSubmitPost({
        path: { campaign_id: campaign.id },
      });
      if (result.data) {
        router.push(`/campaigns/${campaign.id}`);
        return;
      }
      setError(describeCampaignFailure(result.response?.status, result.error));
    } catch {
      setError(describeCampaignFailure(undefined));
    }
    setBusy(false);
  }

  if (draft) {
    return (
      <section className="campaign-wizard">
        <PageHeader
          title="New campaign: review"
          description={
            <>
              <strong>{draft.name}</strong> is saved as a draft. Check the leads below, then submit
              it to start writing the emails. Nothing is sent until you have reviewed and approved
              the drafts.
            </>
          }
        />
        <CampaignSummary
          campaign={draft}
          mailboxLabel={ownMailboxes?.find((m) => m.id === draft.mailbox_id)?.address}
        />
        {error && (
          <p className="notice notice-error" role="alert">
            {error}
          </p>
        )}
        {draft.eligible_count === 0 && (
          <p className="notice notice-info" role="status">
            No lead in this segment is eligible, so there is nothing to draft. Choose another
            segment.
          </p>
        )}
        <div className="row-actions campaign-review-actions">
          <Button variant="primary"
            disabled={busy || draft.eligible_count === 0}
            onClick={() => void submit(draft)}
          >
            Submit for drafting
          </Button>
        </div>
      </section>
    );
  }

  return (
    <section className="campaign-wizard">
      <PageHeader
        title="New campaign"
        description="Step 1 of 2: choose the leads. Opted-out and other ineligible leads are kept out automatically and counted in the next step."
      />
      <form className="campaign-form" onSubmit={(e) => void createDraft(e)} aria-label="New campaign">
        <TextField
          label="Campaign name"
          wrapperClassName="campaign-wizard-field"
          value={name}
          maxLength={MAX_CAMPAIGN_NAME_LENGTH}
          onChange={(e) => setName(e.target.value)}
          onBlur={() => setNameTouched(true)}
          error={showNameError ? nameError : null}
        />
        {handoff ? (
          <div className="field campaign-handoff">
            <p>
              <strong>{handoff.count}</strong> lead{handoff.count === 1 ? "" : "s"} selected on the
              Leads page.
            </p>
            <Button
              onClick={() => {
                clearHandoff();
                setHandoff(null);
              }}
            >
              Use a saved segment instead
            </Button>
          </div>
        ) : (
          <SegmentPicker value={segmentId} onChange={setSegmentId} />
        )}
        {ownMailboxes !== null && ownMailboxes.length === 0 && (
          <p className="notice notice-info" role="status">
            {noMailboxHint.message} You can still save a draft, but the campaign cannot send until
            a mailbox is approved.{" "}
            <Link href={noMailboxHint.href}>{noMailboxHint.linkText}</Link>
          </p>
        )}
        {ownMailboxes !== null && ownMailboxes.length > 0 && (
          <Select
            label="Send from mailbox"
            wrapperClassName="campaign-wizard-field"
            value={mailboxId}
            onChange={(e) => setMailboxId(e.target.value)}
          >
            {ownMailboxes.length > 1 && <option value="">Choose a mailbox</option>}
            {ownMailboxes.map((mailbox) => (
              <option key={mailbox.id} value={mailbox.id}>
                {mailbox.display_name ? `${mailbox.display_name} (${mailbox.address})` : mailbox.address}
              </option>
            ))}
          </Select>
        )}
        {/* A click anywhere in the box opens the calendar, not only the small icon (T-274). */}
        <TextField
          label={`Target date (optional, ${PLANNED_NOTE})`}
          wrapperClassName="campaign-wizard-field"
          type="date"
          value={targetDate}
          onChange={(e) => setTargetDate(e.target.value)}
          onClick={(e) => openDatePicker(e.currentTarget)}
        />
        {dateError && (
          <p className="notice notice-error" role="alert">
            {dateError}
          </p>
        )}
        <fieldset className="card settings-override-card">
          <legend>Campaign sending settings (default: global)</legend>
          <label className="field field-checkbox">
            <input
              type="checkbox"
              checked={customize}
              disabled={defaults.failed}
              onChange={(e) => setCustomize(e.target.checked)}
            />
            <span>Customize settings for this campaign</span>
          </label>
          {defaults.failed && (
            <p className="field-hint">The global settings could not be loaded right now.</p>
          )}
          {!customize && (
            <p className="field-hint">
              This campaign uses the global settings set by the admin. No approval is needed.
            </p>
          )}
          {customize && overrideDraft && (
            <SettingsOverrideFields
              idPrefix="create-override"
              draft={overrideDraft}
              reason={overrideReason}
              context={defaults.context ?? undefined}
              onChange={(key, value) => setOverrideEdits((previous) => ({ ...previous, [key]: value }))}
              onReasonChange={setOverrideReason}
            />
          )}
        </fieldset>
        {error && (
          <p className="notice notice-error" role="alert">
            {error}
          </p>
        )}
        <div className="campaign-submit-row">
          <Button variant="primary" type="submit" disabled={!canCreate}>
            Create draft and see the leads
          </Button>
          {disabledReason && (
            <p className="campaign-submit-hint" role="status">
              {disabledReason}
            </p>
          )}
        </div>
      </form>
    </section>
  );
}
