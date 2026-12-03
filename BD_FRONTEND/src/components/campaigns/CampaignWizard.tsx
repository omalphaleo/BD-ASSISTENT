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
 */
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import CampaignSummary from "@/components/campaigns/CampaignSummary";
import SegmentPicker from "@/components/campaigns/SegmentPicker";
import {
  createCampaignCampaignsPost,
  submitCampaignCampaignsCampaignIdSubmitPost,
  type CampaignResponse,
} from "@/lib/campaigns/api";
import {
  describeCampaignFailure,
  isValidName,
  MAX_CAMPAIGN_NAME_LENGTH,
  openDatePicker,
  PLANNED_NOTE,
  targetDateError,
} from "@/lib/campaigns/campaigns";
import { clearHandoff, readHandoff, type CampaignHandoff } from "@/lib/campaigns/handoff";

/** Renders step 1 (leads) until a draft exists, then step 2 (review and submit). */
export default function CampaignWizard() {
  const router = useRouter();
  const [name, setName] = useState("");
  const [segmentId, setSegmentId] = useState("");
  const [targetDate, setTargetDate] = useState("");
  const [draft, setDraft] = useState<CampaignResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // The selection passed from the Leads page, if any (read after mount: storage is browser-only).
  const [handoff, setHandoff] = useState<CampaignHandoff | null>(null);
  useEffect(() => {
    // sessionStorage exists only in the browser, so it is read after mount (reading it while
    // rendering would differ from the server's HTML); one update, no loop.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setHandoff(readHandoff());
  }, []);

  const dateError = targetDateError(targetDate);
  const canCreate = isValidName(name) && (handoff !== null || segmentId !== "") && dateError === null && !busy;

  /** The one lead source of the request (the server refuses a request that names two). */
  function leadSource() {
    if (handoff === null) return { segment_id: segmentId };
    return handoff.personIds === null
      ? { filters: handoff.filters }
      : { person_ids: handoff.personIds };
  }

  async function createDraft(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const result = await createCampaignCampaignsPost({
        body: {
          name: name.trim(),
          ...leadSource(),
          target_completion_date: targetDate === "" ? null : targetDate,
        },
      });
      if (result.data) {
        clearHandoff(); // the draft now holds the leads; a reload must not reuse the selection
        setDraft(result.data);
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
      <section>
        <h1>New campaign: review</h1>
        <p>
          <strong>{draft.name}</strong> is saved as a draft. Check the leads below, then submit it
          to start writing the emails. Nothing is sent until you have reviewed and approved the
          drafts.
        </p>
        <CampaignSummary campaign={draft} />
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
          <button
            className="button"
            type="button"
            disabled={busy || draft.eligible_count === 0}
            onClick={() => void submit(draft)}
          >
            Submit for drafting
          </button>
        </div>
      </section>
    );
  }

  return (
    <section>
      <h1>New campaign</h1>
      <p>
        Step 1 of 2: choose the leads. Opted-out and other ineligible leads are kept out
        automatically and counted in the next step.
      </p>
      <form className="campaign-form" onSubmit={(e) => void createDraft(e)} aria-label="New campaign">
        <label className="field">
          <span>Campaign name</span>
          <input
            type="text"
            value={name}
            maxLength={MAX_CAMPAIGN_NAME_LENGTH}
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        {handoff ? (
          <div className="field campaign-handoff">
            <p>
              <strong>{handoff.count}</strong> lead{handoff.count === 1 ? "" : "s"} selected on the
              Leads page.
            </p>
            <button
              className="button button-secondary"
              type="button"
              onClick={() => {
                clearHandoff();
                setHandoff(null);
              }}
            >
              Use a saved segment instead
            </button>
          </div>
        ) : (
          <SegmentPicker value={segmentId} onChange={setSegmentId} />
        )}
        <label className="field">
          <span>Target date (optional, {PLANNED_NOTE})</span>
          {/* A click anywhere in the box opens the calendar, not only the small icon (T-274). */}
          <input
            type="date"
            value={targetDate}
            onChange={(e) => setTargetDate(e.target.value)}
            onClick={(e) => openDatePicker(e.currentTarget)}
          />
        </label>
        {dateError && (
          <p className="notice notice-error" role="alert">
            {dateError}
          </p>
        )}
        {error && (
          <p className="notice notice-error" role="alert">
            {error}
          </p>
        )}
        <button className="button" type="submit" disabled={!canCreate}>
          Create draft and see the leads
        </button>
      </form>
    </section>
  );
}
