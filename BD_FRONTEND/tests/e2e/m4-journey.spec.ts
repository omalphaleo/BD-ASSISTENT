/**
 * The M4 demo journey in a real browser (finished in task M5-A11; it was removed from the M4 pull
 * request because it was unfinished).
 *
 * Needed as the one end-to-end proof that campaign creation, AI drafting and the review screens
 * work together against the real API, worker and database. A rep imports three synthetic leads,
 * adds them to a campaign, waits for the drafts, edits an AI-written section, sees that the fixed
 * parts cannot be edited, regenerates one sequence, approves, bulk-approves the clean ones, undoes
 * one approval and approves it again.
 *
 * Left out on purpose: the knowledge-base approval and embedding job (admin content screens, no
 * campaign step depends on them here), the simulated AI outage (the browser cannot switch the AI
 * off; the retry behaviour is covered by the backend tests), and any live Gemini call. It needs the
 * worker and APP_ENV=development WITHOUT a Gemini key, so the sample engine writes the drafts.
 * Every run builds unique names and emails and leaves its leads and campaign in the test database.
 */
import { expect, test } from "@playwright/test";

import {
  approveEachSequence,
  buildJourneyLeads,
  createCampaignFromLeads,
  importLeads,
  JOB_TIMEOUT_MS,
  loginAs,
  waitForDrafts,
} from "./journey-helpers";
import { readCredentials } from "./helpers";

test.describe("M4 demo journey", () => {
  test("rep: import, campaign, drafts, edit, regenerate, approve, bulk approve, undo", async ({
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
    const firstSequenceUrl = page.url();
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

    // 4. Approve the first sequence, then bulk-approve the clean ones when there are any. The
    // sample engine's drafts may carry warnings, and only clean ones can be bulk-approved (D-091).
    await page.goto(firstSequenceUrl);
    await page.getByRole("button", { name: "Approve", exact: true }).click();
    await expect(page.getByText("Approved.", { exact: true })).toBeVisible();

    await page.goto(`/review?campaign=${campaignId}`);
    const selectClean = page.getByRole("button", { name: /^Select all \d+ clean$/ });
    if (await selectClean.isVisible()) {
      await selectClean.click();
      await page.getByRole("button", { name: /^Approve selected/ }).click();
      await expect(page.getByRole("group", { name: "Confirm bulk approval" })).toBeVisible();
      await page.getByRole("button", { name: "Confirm approval" }).click();
      await expect(page.getByText(/^Approved \d+ sequences?\./)).toBeVisible();
    } else {
      test.info().annotations.push({
        type: "bulk-approve",
        description: "No clean sequence to bulk-approve (every draft had a warning).",
      });
    }

    // 5. Approve whatever is left one by one (sequences with warnings need a person's look).
    await approveEachSequence(page, campaignId);

    // 6. Undo one approval, then approve it again so the campaign ends fully approved.
    await page.goto(firstSequenceUrl);
    await page.getByRole("button", { name: "Undo approval" }).click();
    await expect(page.getByText("Approval undone.")).toBeVisible();
    await page.getByRole("button", { name: "Approve", exact: true }).click();
    await expect(page.getByText("Approved.", { exact: true })).toBeVisible();
  });
});
