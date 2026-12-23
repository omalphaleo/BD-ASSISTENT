/**
 * The M6 reply journey in a real browser (task M6-B8).
 *
 * Needed as the one end-to-end proof that a reply travels the whole M6 path against the real API,
 * worker and database: the admin simulates a reply to a sent email, the worker classifies it, the
 * rep sees the bell alert, opens the reply, labels it, and marks it handled. Two people take part:
 * an admin prepares the mailbox and sending window and simulates the reply (Simulate reply is
 * admin only), and a rep imports leads, approves a campaign, starts sending and works the reply.
 * It shows: the reply stored and listed with its Simulated badge; the "Label this reply" bell
 * alert opening /replies/<id>; the manual label (which stops the lead's follow-ups); and "Mark
 * handled" with its confirmation.
 *
 * Left out on purpose: the hourly SLA reminder. It is sent by a cron job that a browser cannot
 * wait for, so test_m6_flow_notifications.py proves it (reminders every hour, only the first
 * emailed, stopped by "Mark handled"). The journey does not move the test clock for the same
 * reason, except to skip a weekend.
 *
 * It needs the full stack with the WORKER (import, drafting, scheduler tick, sends, reply
 * triage and notify jobs) running with APP_ENV=development, the mock sender, and NO AI key
 * (GROQ_API_KEY unset): the reply is then "unclassified" and the rep must label it, which is the
 * step this journey drives. With an AI key the classifier may decide by itself and the journey
 * stops with a clear message. It also needs an admin and a rep test account (E2E_*), the seeded
 * writing defaults, and a rep with no other ACTIVE mailbox. The journey changes the sending
 * window while it runs and puts it back in the `finally` block; it leaves its leads, campaign,
 * reply and an inactive mailbox in the test database. Do not run two journeys against one
 * database at the same time.
 */
import { expect, test } from "@playwright/test";

import { readCredentials } from "./helpers";
import {
  addRepMailbox,
  approveCampaignAsAdmin,
  buildJourneyLeads,
  createCampaignFromLeads,
  deactivateMailbox,
  importLeads,
  JOB_TIMEOUT_MS,
  leadStatusRow,
  loginAs,
  readSendingWindow,
  requestCampaignApproval,
  resetClock,
  saveSendingWindow,
  simulateReplyTo,
  skipWeekend,
  startCampaignSending,
  statusPanel,
  TICK_TIMEOUT_MS,
  waitForDrafts,
  type SendingWindow,
} from "./journey-helpers";

/** A neutral reply with no unsubscribe or bounce wording, so only the classifier (or a person) decides. */
const REPLY_TEXT = "Thanks for reaching out. Let me check with my team and get back to you.";

/** The category the rep picks when labeling (a real category that stops the sequence, D-093). */
const LABEL_CHOICE = "Interested";

test.describe("M6 reply journey", () => {
  test("admin simulates a reply; rep sees the alert, labels it and marks it handled", async ({
    browser,
  }) => {
    test.setTimeout(JOB_TIMEOUT_MS * 8);
    const run = Date.now().toString(36);
    const leads = buildJourneyLeads(run);
    const campaignName = `E2E M6 ${run}`;
    const mailboxAddress = `e2e-m6-${run}@example.test`;
    const rep = readCredentials("rep");
    const admin = readCredentials("admin");

    const repContext = await browser.newContext();
    const adminContext = await browser.newContext();
    const repPage = await repContext.newPage();
    const adminPage = await adminContext.newPage();
    let originalWindow: SendingWindow | null = null;
    let mailboxCreated = false;

    try {
      await loginAs(adminPage, admin);
      await loginAs(repPage, rep);

      // 1. Admin: a mailbox for the rep and a sending window open all day (any time of day works).
      await addRepMailbox(adminPage, rep.email, mailboxAddress);
      mailboxCreated = true;
      originalWindow = await readSendingWindow(adminPage);
      await saveSendingWindow(adminPage, ["00:00", "23:59"]);

      // 2. Rep: leads, campaign, drafts, approval of every sequence, then start sending.
      await importLeads(repPage, leads);
      const campaignId = await createCampaignFromLeads(repPage, leads, campaignName);
      await waitForDrafts(repPage, campaignId);
      await requestCampaignApproval(repPage, campaignId);
      await approveCampaignAsAdmin(adminPage, campaignId);
      await skipWeekend(adminPage); // sends are Monday to Friday; this may move the test clock
      await startCampaignSending(repPage, campaignId);

      // 3. The scheduler tick sends the first emails; wait until the first lead's email is sent.
      const replier = leads.fullNames[0];
      await expect(async () => {
        await repPage.reload();
        await expect(leadStatusRow(repPage, replier).getByRole("cell").nth(1)).toContainText("Sent");
      }).toPass({ timeout: TICK_TIMEOUT_MS, intervals: [5_000] });

      // 4. Admin simulates the lead's reply (Simulate reply works only with the mock sender).
      await simulateReplyTo(adminPage, {
        recipientName: replier,
        campaignName,
        text: REPLY_TEXT,
      });

      // 5. The worker triages the reply; the rep's bell shows "Label this reply" and opens it.
      const alertName = new RegExp(`Label this reply in campaign ${campaignName}`);
      await expect(async () => {
        await repPage.goto("/dashboard");
        await repPage.getByRole("button", { name: /notification/i }).first().click();
        await expect(repPage.getByRole("button", { name: alertName })).toBeVisible();
      }).toPass({ timeout: JOB_TIMEOUT_MS, intervals: [3_000] });
      await repPage.getByRole("button", { name: alertName }).click();
      await expect(repPage).toHaveURL(/\/replies\/[0-9a-f-]{36}$/);

      // 6. The reply screen: our email and the reply as text, and the label control (the reply
      // is unclassified, because there is no AI key). A reply that needs no label means an AI
      // key is set; say so instead of failing on a missing control.
      await expect(repPage.getByRole("heading", { level: 1 })).toBeVisible();
      const labelPicker = repPage.getByLabel("Label this reply as");
      expect(
        await labelPicker.count(),
        "the reply needs no label: is GROQ_API_KEY set? This journey expects the AI to be off",
      ).toBe(1);
      await expect(repPage.getByText(REPLY_TEXT)).toBeVisible();

      // 7. The rep labels it; the confirmation warns that it may stop the sequence.
      await labelPicker.selectOption({ label: LABEL_CHOICE });
      await repPage.getByRole("button", { name: "Apply label" }).click();
      const labelDialog = repPage.getByRole("alertdialog");
      await expect(labelDialog).toContainText(`Label this reply as ${LABEL_CHOICE}?`);
      await labelDialog.getByRole("button", { name: "Apply label" }).click();
      await expect(repPage.getByText("Reply labeled")).toBeVisible();
      await expect(repPage.getByLabel("Label this reply as")).toHaveCount(0); // no longer needs one

      // 8. The label stopped the lead's follow-ups; the other leads keep their sequences.
      await repPage.goto(`/campaigns/${campaignId}`);
      await expect(statusPanel(repPage)).toBeVisible();
      const stopped = leadStatusRow(repPage, replier).getByRole("cell");
      await expect(stopped.nth(2)).toContainText("Cancelled");
      const other = leadStatusRow(repPage, leads.fullNames[1]).getByRole("cell");
      await expect(other.nth(2)).not.toContainText("Cancelled");

      // 9. The Replies list shows the reply with its Simulated badge; open it and mark it handled.
      await repPage.goto("/replies");
      await expect(repPage.getByText("Simulated").first()).toBeVisible();
      await repPage.getByRole("link", { name: /^Re:/ }).first().click();
      await expect(repPage).toHaveURL(/\/replies\/[0-9a-f-]{36}$/);
      await repPage.getByRole("button", { name: "Mark handled" }).click();
      const handledDialog = repPage.getByRole("dialog");
      await expect(handledDialog).toContainText("Mark this reply as handled?");
      // The reply was labelled by a person above, so only manual handling is possible.
      await handledDialog.getByRole("radio", { name: "Handle manually" }).check();
      await handledDialog.getByLabel("Result").selectOption({ label: LABEL_CHOICE });
      await handledDialog.getByRole("button", { name: "Mark handled" }).click();
      await expect(repPage.getByText("Marked as handled")).toBeVisible();
      await expect(repPage.getByRole("button", { name: "Mark handled" })).toBeDisabled();

      // 10. It leaves the "Not handled" list: the status filter finds it under Handled.
      await repPage.goto("/replies?status=handled");
      await expect(repPage.getByRole("link", { name: /^Re:/ }).first()).toBeVisible();
    } finally {
      // Cleanup, most disruptive first: a clock moved by skipWeekend, the window, the mailbox.
      await resetClock(adminPage);
      if (originalWindow) await saveSendingWindow(adminPage, originalWindow);
      if (mailboxCreated) {
        // Best effort: the server refuses (409) to deactivate a mailbox that a running campaign
        // still sends from, and a cleanup error must not hide the real failure of the journey.
        await deactivateMailbox(adminPage, mailboxAddress).catch((error: unknown) => {
          console.warn(`Could not deactivate ${mailboxAddress}; do it by hand.`, error);
        });
      }
      await repContext.close();
      await adminContext.close();
    }
  });
});
