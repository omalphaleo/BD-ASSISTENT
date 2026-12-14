/**
 * The M4 demo journey in a real browser (finished in task M5-A11; it was removed from the M4 pull
 * request because it was unfinished).
 *
 * Needed as the one end-to-end proof that campaign creation, AI drafting and the review screens
 * work together against the real API, worker and database. A rep imports three synthetic leads,
 * adds them to a campaign, waits for the drafts, edits an AI-written section, sees that the fixed
 * parts cannot be edited, regenerates one sequence and requests approval for each lead
 * (T-224: approval is per lead). The admin approval and Schedule Sending steps are
 * covered by a later journey.
 *
 * Left out on purpose: the knowledge-base approval and embedding job (admin content screens, no
 * campaign step depends on them here), the simulated AI outage (the browser cannot switch the AI
 * off; the retry behaviour is covered by the backend tests), and any live Gemini call. It needs the
 * worker and APP_ENV=development WITHOUT a Gemini key, so the sample engine writes the drafts.
 * Every run builds unique names and emails and leaves its leads and campaign in the test database.
 */
import { expect, test } from "@playwright/test";

import {
  buildJourneyLeads,
  createCampaignFromLeads,
  importLeads,
  JOB_TIMEOUT_MS,
  loginAs,
  requestCampaignApproval,
  waitForDrafts,
} from "./journey-helpers";
import { readCredentials } from "./helpers";

test.describe("M4 demo journey", () => {
  test("rep: import, campaign, drafts, edit, regenerate, request approval", async ({
    page,
  }) => {
    test.setTimeout(JOB_TIMEOUT_MS * 6);
    const run = Date.now().toString(36);
    const leads = buildJourneyLeads(run);

    await loginAs(page, readCredentials("rep"));

    // 1. Leads and campaign: the drafts are written by the worker's drafting job.
    await importLeads(page, leads);
    const campaignId = await createCampaignFromLeads(page, leads, `E2E M4 ${run}`);
    await waitForDrafts(page, campaignId);

    // 2. Open the first sequence, expand the first email accordion, and edit one AI-written part;
    // the checks run again.
    await page.getByRole("link", { name: "Open" }).first().click();
    await expect(page).toHaveURL(/\/review\/[0-9a-f-]{36}$/);
    await page.getByRole("article", { name: "First email" }).getByRole("button").first().click();
    const editForm = page.getByRole("form", { name: /^Edit / }).first();
    await expect(editForm.getByText(/greeting, call to action and signature are fixed/)).toBeVisible();
    const section = editForm.locator("textarea").last();
    await section.fill(`${await section.inputValue()} Happy to share more detail.`);
    await editForm.getByRole("button", { name: "Save changes" }).click();
    await expect(page.getByText("Saved. The checks ran again.")).toBeVisible();

    // 3. Regenerate the second sequence; the worker writes it again and it returns to the queue.
    await page.goto(`/review?campaign=${campaignId}`);
    await page.getByRole("link", { name: "Open" }).nth(1).click();
    await page.getByRole("button", { name: "Regenerate" }).click();
    await expect(page.getByText(/Writing the emails again/)).toBeVisible();
    await waitForDrafts(page, campaignId);

    // 4. Request approval for each lead from the campaign page (rep). The admin's approval and
    // Schedule Sending are covered by a later journey.
    await requestCampaignApproval(page, campaignId);
  });
});
