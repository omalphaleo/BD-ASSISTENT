/**
 * The M5 demo journey in a real browser (task M5-A11).
 *
 * Needed as the one end-to-end proof that planning, the scheduler, the send pipeline, the mock
 * sender, the Outbox, the admin settings, the test clock and the dashboard work together against
 * the real API, worker and database. Two people take part: an admin prepares the mailbox, limits
 * and clock, and a rep imports leads, approves a campaign, starts sending, pauses, resumes and
 * opts a lead out. It shows: a mailbox daily limit holding one first email back with its reason;
 * an email "as the recipient sees it" with the Unsubscribe button; a follow-up in the same thread
 * (In-Reply-To and References) after the clock moves forward; an opted-out lead's follow-ups
 * cancelled; and the dashboard and bell.
 *
 * Left out on purpose (the browser cannot do them; the backend tests cover them): killing the
 * worker mid-send with no duplicate (test_outreach_recovery, test_outreach_send_concurrency) and
 * a real failed send with its alert (test_outreach_retries, test_notifications_failed_send).
 * Nothing leaves the machine: only the mock sender exists in M5.
 *
 * It needs the full stack with the WORKER (import, drafting, scheduler tick and sends) running
 * with APP_ENV=development and no Gemini key, an admin and a rep test account (E2E_*), and the
 * seeded writing defaults. The rep must have no other ACTIVE mailbox (a campaign uses the owner's
 * single active mailbox). The journey changes global settings while it runs (window, daily cap,
 * clock) and puts them back in the `finally` block; it leaves its leads, campaign and an inactive
 * mailbox in the test database. Do not run two journeys against one database at the same time.
 */
import { expect, test, type Page } from "@playwright/test";

import { readCredentials } from "./helpers";
import {
  advanceClockDays,
  requestCampaignApproval,
  buildJourneyLeads,
  createCampaignFromLeads,
  importLeads,
  JOB_TIMEOUT_MS,
  LEAD_COUNT,
  loginAs,
  resetClock,
  skipWeekend,
  TICK_TIMEOUT_MS,
  waitForDrafts,
} from "./journey-helpers";

/** Days the clock jumps so every follow-up (business day 3 and 7) is certainly due. */
const CLOCK_JUMP_DAYS = 10;

/** Daily cap used to hold one of the three first emails back. */
const TIGHT_DAILY_CAP = "2";

/** The limit fields the journey edits or restores, by their visible label. */
const LIMIT_LABELS = [
  "Maximum emails per sending account in one day",
  "Maximum emails per sending account in one hour",
  "Maximum emails to one contact in 30 days",
  "Minimum days between emails to the same contact",
  "Maximum contacts emailed per company in one day",
  "Waiting period before a company can be in a new campaign (days)",
  "Daily sending start time (HH:MM)",
  "Daily sending end time (HH:MM)",
] as const;

type LimitValues = Record<(typeof LIMIT_LABELS)[number], string>;

/** Reads every limit field of the admin screen, so the journey can put the values back. */
async function readLimits(adminPage: Page): Promise<LimitValues> {
  await adminPage.goto("/admin/limits");
  const form = adminPage.getByRole("form", { name: "Sending limits" });
  await expect(form).toBeVisible();
  const values = {} as LimitValues;
  for (const label of LIMIT_LABELS) {
    values[label] = await form.getByLabel(label, { exact: true }).inputValue();
  }
  return values;
}

/** Writes the given limit fields (others stay as they are) and saves the form. */
async function saveLimits(adminPage: Page, changes: Partial<LimitValues>): Promise<void> {
  await adminPage.goto("/admin/limits");
  const form = adminPage.getByRole("form", { name: "Sending limits" });
  await expect(form).toBeVisible();
  for (const [label, value] of Object.entries(changes)) {
    await form.getByLabel(label, { exact: true }).fill(value);
  }
  await form.getByRole("button", { name: "Save limits" }).click();
  await expect(adminPage.getByText("The sending limits were saved.")).toBeVisible();
}

/** The "Status per lead" block of the campaign page. */
function statusPanel(page: Page) {
  return page.getByRole("heading", { name: "Status per lead" }).locator("xpath=..");
}

/** One lead's row in the status table; its cells are: lead, first email, follow-up 1, follow-up 2. */
function leadRow(page: Page, fullName: string) {
  return statusPanel(page).getByRole("row").filter({ hasText: fullName });
}

/** Re-reads the status table until `check` passes (the scheduler tick runs once a minute). */
async function untilStatus(page: Page, check: () => Promise<void>): Promise<void> {
  await expect(async () => {
    // The panel auto-refreshes only every 30 s, so reload the page to re-read it now.
    await page.reload();
    await check();
  }).toPass({ timeout: TICK_TIMEOUT_MS, intervals: [5_000] });
}

test.describe("M5 demo journey", () => {
  test("rep and admin: start, daily limit, recipient view, thread, pause, opt-out, dashboard", async ({
    browser,
  }) => {
    test.setTimeout(JOB_TIMEOUT_MS * 12);
    const run = Date.now().toString(36);
    const leads = buildJourneyLeads(run);
    const campaignName = `E2E M5 ${run}`;
    const mailboxAddress = `e2e-${run}@example.test`;
    const rep = readCredentials("rep");
    const admin = readCredentials("admin");

    const repContext = await browser.newContext();
    const adminContext = await browser.newContext();
    const repPage = await repContext.newPage();
    const adminPage = await adminContext.newPage();
    let originalLimits: LimitValues | null = null;
    let mailboxCreated = false;

    try {
      await loginAs(adminPage, admin);
      await loginAs(repPage, rep);

      // 1. Admin: a mailbox for the rep, an all-day window and a daily cap of 2.
      await adminPage.goto("/admin/mailboxes");
      const mailboxes = adminPage.getByRole("region", { name: "Mailboxes" });
      await expect(mailboxes).toBeVisible();
      const otherActive = mailboxes
        .getByRole("row")
        .filter({ hasText: rep.email })
        .filter({ hasText: /Active/ });
      expect(
        await otherActive.count(),
        "the rep already has an active mailbox: deactivate it first (a campaign needs exactly one)",
      ).toBe(0);
      const addForm = adminPage.getByRole("form", { name: "Add a mailbox" });
      await addForm.getByLabel("Address").fill(mailboxAddress);
      await addForm.getByLabel("Owner").selectOption({ label: rep.email });
      await addForm.getByRole("button", { name: "Add mailbox" }).click();
      await expect(mailboxes.getByRole("row").filter({ hasText: mailboxAddress })).toBeVisible();
      mailboxCreated = true;

      originalLimits = await readLimits(adminPage);
      await saveLimits(adminPage, {
        "Maximum emails per sending account in one day": TIGHT_DAILY_CAP,
        "Daily sending start time (HH:MM)": "00:00",
        "Daily sending end time (HH:MM)": "23:59",
      });

      // 2. Rep: leads, campaign, drafts, approval of every sequence.
      await importLeads(repPage, leads);
      const campaignId = await createCampaignFromLeads(repPage, leads, campaignName);
      await waitForDrafts(repPage, campaignId);
      await requestCampaignApproval(repPage, campaignId);

      // 3. Admin: make sure "today" is a weekday, then the rep starts sending (with confirmation).
      await skipWeekend(adminPage);
      await repPage.goto(`/campaigns/${campaignId}`);
      await repPage.getByRole("button", { name: "Schedule Sending" }).click();
      await expect(repPage.getByRole("region", { name: "Launch campaign" })).toBeVisible();
      // "Start now" is offered inside the sending window; outside it the first slot is picked.
      await expect(repPage.getByRole("radio").first()).toBeVisible();
      if ((await repPage.getByRole("radio", { name: "Start now" }).count()) === 0) {
        await repPage.getByRole("radio").first().click();
      }
      await repPage.getByRole("button", { name: /Start Sending Now|Schedule Sending/ }).click();
      await expect(repPage.getByText(`Sending started: ${LEAD_COUNT} leads sending`)).toBeVisible();
      await expect(repPage.getByRole("heading", { name: "Completion estimate" })).toBeVisible();

      // 4. The tick sends two first emails and holds the third back with its reason.
      await untilStatus(repPage, async () => {
        await expect(statusPanel(repPage).getByText("Mailbox daily limit")).toHaveCount(1);
        await expect(statusPanel(repPage).getByRole("row").filter({ hasText: "Sent" })).toHaveCount(2);
      });
      const deferredIndex = await (async () => {
        for (let index = 0; index < LEAD_COUNT; index += 1) {
          const held = leadRow(repPage, leads.fullNames[index]).filter({
            hasText: "Mailbox daily limit",
          });
          if ((await held.count()) === 1) return index;
        }
        throw new Error("No lead row shows the daily-limit reason");
      })();
      const sentIndexes = [0, 1, 2].filter((index) => index !== deferredIndex);
      const [optOutIndex, threadIndex] = sentIndexes;

      // 5. The Outbox: the held email shows its reason, and a sent email is shown as the recipient
      // sees it, with the Unsubscribe button (inside the sandboxed iframe).
      await repPage.goto("/outbox");
      await repPage.getByLabel("Campaign").selectOption({ label: campaignName });
      await expect(
        repPage.getByRole("row").filter({ hasText: leads.fullNames[deferredIndex] }).filter({
          hasText: "Mailbox daily limit",
        }),
      ).toBeVisible();
      await expect(repPage.getByText("Would be blocked in real mode").first()).toBeVisible();
      await repPage
        .getByRole("row")
        .filter({ hasText: leads.fullNames[threadIndex] })
        .filter({ hasText: "Sent" })
        .getByRole("link", { name: "Open" })
        .click();
      await expect(repPage.getByRole("heading", { name: "As the recipient sees it" })).toBeVisible();
      const frame = repPage.frameLocator('iframe[title="Email as the recipient sees it"]');
      await expect(frame.getByText(/unsubscribe/i).first()).toBeVisible();
      await expect(repPage.getByRole("heading", { name: "Plain text" })).toBeVisible();

      // 6. Admin puts the daily cap back; the rep pauses and explicitly resumes (D-015).
      await saveLimits(adminPage, {
        "Maximum emails per sending account in one day": originalLimits["Maximum emails per sending account in one day"],
      });
      await repPage.goto(`/campaigns/${campaignId}`);
      await repPage.getByRole("button", { name: "Pause" }).click();
      await expect(repPage.getByText(/^Paused: \d+ emails are on hold\./)).toBeVisible();
      await repPage.getByRole("button", { name: "Resume" }).click();
      await expect(repPage.getByText(/^Resumed: \d+ emails are planned again from now\./)).toBeVisible();

      // 7. The rep opts one of the two contacted leads out; the other keeps its sequence.
      await repPage.goto("/opt-outs");
      const optOutForm = repPage.getByRole("form", { name: "Add opt-out" });
      await optOutForm.getByLabel("Email address").fill(leads.emails[optOutIndex]);
      await optOutForm.getByRole("button", { name: "Add opt-out" }).click();
      await expect(repPage.getByText(leads.emails[optOutIndex]).first()).toBeVisible();

      // 8. Admin moves the clock forward; follow-ups are due. The opted-out lead's follow-ups are
      // cancelled, the other lead gets follow-up 1, and the held first email is finally sent.
      await advanceClockDays(adminPage, CLOCK_JUMP_DAYS);
      await repPage.goto(`/campaigns/${campaignId}`);
      await untilStatus(repPage, async () => {
        const optedOut = leadRow(repPage, leads.fullNames[optOutIndex]).getByRole("cell");
        await expect(optedOut.nth(2)).toContainText("Cancelled");
        await expect(optedOut.nth(3)).not.toContainText("Sent");
        const threaded = leadRow(repPage, leads.fullNames[threadIndex]).getByRole("cell");
        await expect(threaded.nth(2)).toContainText("Sent");
        const late = leadRow(repPage, leads.fullNames[deferredIndex]).getByRole("cell");
        await expect(late.nth(1)).toContainText("Sent");
      });

      // 9. The follow-up sits in the same thread: a "Re:" subject with In-Reply-To and References.
      await repPage.goto("/outbox");
      await repPage.getByLabel("Campaign").selectOption({ label: campaignName });
      await repPage
        .getByRole("row")
        .filter({ hasText: leads.fullNames[threadIndex] })
        .filter({ hasText: "Follow-up 1" })
        .getByRole("link", { name: "Open" })
        .click();
      await expect(repPage.getByRole("heading", { level: 1 })).toHaveText(/^Re:/);
      await expect(repPage.getByRole("rowheader", { name: "In-Reply-To" })).toBeVisible();
      await expect(repPage.getByRole("rowheader", { name: "References" })).toBeVisible();

      // 10. The dashboard shows the rep's own figures, and the header bell opens its list.
      await repPage.goto("/dashboard");
      await expect(repPage.getByRole("heading", { level: 1 })).toBeVisible();
      const sentToday = repPage.locator("li.dash-tile").filter({ hasText: "Sent today" });
      const sentWeek = repPage.locator("li.dash-tile").filter({ hasText: "Sent in the last 7 days" });
      const figures = await Promise.all(
        [sentToday, sentWeek].map(async (tile) =>
          Number((await tile.locator(".dash-value").innerText()).replaceAll(",", "")),
        ),
      );
      expect(figures[0] + figures[1]).toBeGreaterThan(0);
      await repPage.getByRole("button", { name: /notification/i }).first().click();
      await expect(repPage.getByRole("region", { name: "Notifications" })).toBeVisible();
    } finally {
      // Cleanup, most disruptive first: the shifted clock, then the limits, then the mailbox.
      await resetClock(adminPage);
      if (originalLimits) await saveLimits(adminPage, originalLimits);
      if (mailboxCreated) {
        await adminPage.goto("/admin/mailboxes");
        await adminPage
          .getByRole("row")
          .filter({ hasText: mailboxAddress })
          .getByRole("button", { name: "Deactivate" })
          .click();
        await expect(
          adminPage.getByRole("row").filter({ hasText: mailboxAddress }).getByText("Inactive"),
        ).toBeVisible();
      }
      await repContext.close();
      await adminContext.close();
    }
  });
});
