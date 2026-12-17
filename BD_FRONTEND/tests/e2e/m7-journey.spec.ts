/**
 * The M7 mailbox journey in a real browser (task M7-B9).
 *
 * Needed as the one end-to-end proof that the Microsoft mailbox gate works through the screens
 * against the real API, worker and database: an admin connects a mailbox (approved at once), a
 * rep connects theirs and sees "Pending Approval" (and the campaign wizard explains why
 * it cannot send), the admin approves from /admin/mailboxes, the rep is told in the bell and can
 * now send, a campaign sends its first emails through "Microsoft", a prospect's reply is polled
 * and the rep labels it, and finally the admin revokes the mailbox: the rep is told, the screens
 * show it, and nothing more is sent even when follow-ups fall due.
 *
 * Microsoft is the local HTTPS fake `BD_BACKEND/tests/e2e_fake_microsoft.py` (it wraps the A9
 * `FakeMicrosoft`); this file drives it through its `/__test/*` controls. It is NOT part of
 * `make check` and needs a separate, GRAPH-MODE stack:
 *   1. Start the fake (from BD_BACKEND, with the backend's Python environment):
 *        PYTHONPATH=. uv run python tests/e2e_fake_microsoft.py
 *      It prints the certificate path (SSL_CERT_FILE below).
 *   2. Start the database, then the API AND the worker natively (not the mock-mode compose
 *      stack the M4 to M6 journeys use), both with this environment:
 *        APP_ENV=development  MAIL_PROVIDER=graph  GROQ_API_KEY= (unset: the reply must need a label)
 *        MS_CLIENT_ID=e2e-client  MS_CLIENT_SECRET=e2e-secret  MS_TENANT_ID=e2e-tenant
 *        MS_REDIRECT_URI=http://localhost:8000/api/mail/oauth/callback
 *        MAIL_TOKEN_ENCRYPTION_KEY=<a Fernet key>
 *        MS_AUTHORITY_URL=https://localhost:9100/login
 *        MS_GRAPH_BASE_URL=https://localhost:9100/graph/v1.0
 *        SSL_CERT_FILE=<certificate path printed by the fake>
 *      The worker must run the scheduler tick, the send jobs and the mail poll (every 3 minutes).
 *   3. Start the frontend and run `npm run test:e2e -- m7-journey` with the E2E_ADMIN_* and
 *      E2E_REP_* accounts (see helpers.ts). E2E_FAKE_MS_URL overrides https://localhost:9100.
 *
 * The rep and the admin must have no other ACTIVE mailbox (the journey adds one for each). It
 * puts the sending window, the test-recipient list and the clock back in `finally`; it leaves its
 * leads, campaign and two inactive mailboxes in the test database. D-081 still applies: the
 * prospects' addresses are put on the test-recipient list first, because nothing else may be
 * sent while real sending is off. Do not run two journeys against one database at once.
 */
import { expect, request, test, type APIRequestContext, type Page } from "@playwright/test";

import { readCredentials } from "./helpers";
import {
  addRepMailbox,
  advanceClockDays,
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
  skipWeekend,
  startCampaignSending,
  statusPanel,
  TICK_TIMEOUT_MS,
  waitForDrafts,
  type JourneyLeads,
  type SendingWindow,
} from "./journey-helpers";

const FAKE_MS_URL = process.env.E2E_FAKE_MS_URL ?? "https://localhost:9100";

/** The mail poll runs every 3 minutes per mailbox; allow two rounds before giving up. */
const POLL_TIMEOUT_MS = 7 * 60_000;

/** A neutral reply (no unsubscribe or bounce wording), so only a person decides its label. */
const REPLY_TEXT = "Thanks for reaching out. Let me check with my team and get back to you.";
const LABEL_CHOICE = "Interested";
const REVOKE_REASON = "Journey check: access withdrawn";

/** Talks to the fake Microsoft's test controls (self-signed certificate, so no TLS checks). */
async function openFakeControls(): Promise<APIRequestContext> {
  const controls = await request.newContext({ baseURL: FAKE_MS_URL, ignoreHTTPSErrors: true });
  const health = await controls.get("/__test/health").catch(() => null);
  expect(
    health?.ok(),
    `The fake Microsoft is not running at ${FAKE_MS_URL}: start tests/e2e_fake_microsoft.py (see the header of this file).`,
  ).toBeTruthy();
  return controls;
}

/** Chooses which account the next Microsoft sign-in uses; it must equal the app's mailbox address. */
async function signInAs(controls: APIRequestContext, mailbox: string): Promise<void> {
  const answer = await controls.post("/__test/sign-in-as", { data: { mail: mailbox } });
  expect(answer.ok()).toBeTruthy();
}

/** How many emails the fake Microsoft holds in the mailbox's Sent Items. */
async function sentCount(controls: APIRequestContext, mailbox: string): Promise<number> {
  const answer = await controls.get("/__test/sent", { params: { mailbox } });
  return ((await answer.json()) as { count: number }).count;
}

/** Opens My mailboxes, presses Connect on the mailbox's card and waits for the return banner. */
async function connectFromMyMailboxes(page: Page, mailbox: string): Promise<void> {
  await page.goto("/mailboxes");
  const card = page.getByRole("row", { name: mailbox });
  await expect(card).toBeVisible();
  // T-548: the connect button sits in the page header, not on the row.
  await page.getByRole("button", { name: /Connect Outlook Mailbox/ }).click();
  // The browser goes to the fake Microsoft, which sends it straight back to the backend callback.
  await expect(page.getByText("Outlook connected.")).toBeVisible({ timeout: 30_000 });
  await expect(page).toHaveURL(/\/mailboxes$/);
}

/** The badge text of one mailbox card on My mailboxes. */
function mailboxCard(page: Page, mailbox: string) {
  return page.getByRole("row", { name: mailbox });
}

/** Admin: the mailbox's row in the "Connection requests" card, after picking the status filter. */
async function approvalsRow(adminPage: Page, mailbox: string, filter: string) {
  await adminPage.goto("/admin/mailboxes");
  const region = adminPage.getByRole("region", { name: "Connection requests" });
  // The Pending pill carries its count ("Pending (1)"), so match the start of the name.
  await region.getByRole("radio", { name: new RegExp(`^${filter}`) }).click();
  const row = region.getByRole("row").filter({ hasText: mailbox });
  await expect(row).toBeVisible();
  return row;
}

/** Opens the bell and waits for an alert whose title matches, then returns its button. */
async function waitForBellAlert(page: Page, title: RegExp, timeout = JOB_TIMEOUT_MS) {
  await expect(async () => {
    await page.goto("/dashboard");
    await page.getByRole("button", { name: /notification/i }).first().click();
    await expect(page.getByRole("button", { name: title })).toBeVisible();
  }).toPass({ timeout, intervals: [3_000] });
  return page.getByRole("button", { name: title });
}

/** Opens the leads of the journey in a new-campaign wizard (the same steps as the shared helper). */
async function openWizardWithLeads(page: Page, leads: JourneyLeads): Promise<void> {
  await page.goto("/leads");
  await page.getByRole("button", { name: "Filter by" }).click();
  await page.getByRole("button", { name: /^Job title/ }).click();
  await page.getByRole("textbox", { name: /^Job title/ }).fill(leads.title);
  await page.getByRole("textbox", { name: /^Job title/ }).press("Enter");
  await page.getByRole("button", { name: "Apply filters" }).click();
  await expect(page.getByRole("link", { name: leads.fullNames[0] })).toBeVisible();
  await page.getByLabel("Select all leads on this page").check();
  await page.getByRole("button", { name: "Add to campaign" }).click();
  await expect(page.getByRole("heading", { name: "New campaign", level: 1 })).toBeVisible();
}

/** Admin: puts the addresses on the test-recipient list (D-081) and saves it. */
async function addTestRecipients(adminPage: Page, addresses: string[]): Promise<void> {
  await adminPage.goto("/dev-testing/test-recipients");
  const panel = adminPage.getByRole("region", { name: "Test recipients" });
  for (const address of addresses) {
    await panel.getByLabel("Add an address").fill(address);
    await panel.getByRole("button", { name: "Add to list" }).click();
  }
  await panel.getByRole("button", { name: "Save list" }).click();
  await expect(adminPage.getByText("The test recipients were saved.")).toBeVisible();
}

/** Admin: takes the addresses off the test-recipient list again (cleanup). */
async function removeTestRecipients(adminPage: Page, addresses: string[]): Promise<void> {
  await adminPage.goto("/dev-testing/test-recipients");
  const panel = adminPage.getByRole("region", { name: "Test recipients" });
  for (const address of addresses) {
    const remove = panel.getByRole("button", { name: `Remove ${address}` });
    if ((await remove.count()) > 0) await remove.click();
  }
  await panel.getByRole("button", { name: "Save list" }).click();
  await expect(adminPage.getByText("The test recipients were saved.")).toBeVisible();
}

test.describe("M7 mailbox journey", () => {
  test("connect, wait for approval, approve, send, reply, revoke", async ({ browser }) => {
    test.setTimeout(POLL_TIMEOUT_MS + TICK_TIMEOUT_MS * 4 + JOB_TIMEOUT_MS * 6);
    const run = Date.now().toString(36);
    const leads = buildJourneyLeads(run);
    const campaignName = `E2E M7 ${run}`;
    const adminMailbox = `e2e-m7-admin-${run}@example.test`;
    const repMailbox = `e2e-m7-rep-${run}@example.test`;
    const rep = readCredentials("rep");
    const admin = readCredentials("admin");
    const controls = await openFakeControls();

    const options = { ignoreHTTPSErrors: true }; // the browser follows the fake's sign-in page
    const repContext = await browser.newContext(options);
    const adminContext = await browser.newContext(options);
    const repPage = await repContext.newPage();
    const adminPage = await adminContext.newPage();
    let originalWindow: SendingWindow | null = null;
    const mailboxesAdded: string[] = [];
    let recipientsAdded = false;

    try {
      await controls.post("/__test/reset");
      await loginAs(adminPage, admin);
      await loginAs(repPage, rep);

      // 1. Admin: one mailbox each (not connected yet), a sending window open all day, and the
      //    prospects on the test-recipient list (nothing else may be delivered, D-081).
      await addRepMailbox(adminPage, admin.email, adminMailbox);
      mailboxesAdded.push(adminMailbox);
      await addRepMailbox(adminPage, rep.email, repMailbox);
      mailboxesAdded.push(repMailbox);
      originalWindow = await readSendingWindow(adminPage);
      await saveSendingWindow(adminPage, ["00:00", "23:59"]);
      await addTestRecipients(adminPage, leads.emails);
      recipientsAdded = true;

      // 2. Admin connects: an Admin's mailbox is approved at once.
      await signInAs(controls, adminMailbox);
      await connectFromMyMailboxes(adminPage, adminMailbox);
      await expect(mailboxCard(adminPage, adminMailbox)).toContainText("Approved");

      // 3. Rep connects: the card says "Pending Approval", and the admin is told.
      await signInAs(controls, repMailbox);
      await connectFromMyMailboxes(repPage, repMailbox);
      await expect(mailboxCard(repPage, repMailbox)).toContainText("Pending Approval");
      await waitForBellAlert(adminPage, /waiting for approval/);

      // 4. The wizard offers the rep no sender and says why (the server is the real gate).
      await importLeads(repPage, leads);
      await openWizardWithLeads(repPage, leads);
      await expect(repPage.getByText("Your mailbox is waiting for admin approval.")).toBeVisible();
      await expect(repPage.getByLabel("Send from mailbox")).toHaveCount(0);

      // 5. Admin approves from the pending list; the rep is told and the mailbox shows Approved.
      const pendingRow = await approvalsRow(adminPage, repMailbox, "Pending");
      await pendingRow.getByRole("button", { name: "Approve" }).click();
      await expect(adminPage.getByText(`${repMailbox} was approved.`)).toBeVisible();
      await waitForBellAlert(repPage, /Your mailbox was approved/);
      await repPage.goto("/mailboxes");
      await expect(mailboxCard(repPage, repMailbox)).toContainText("Approved");

      // 6. The campaign now picks the mailbox (the wizard offers it), and it is approved, started.
      await openWizardWithLeads(repPage, leads);
      await expect(repPage.getByText("Your mailbox is waiting for admin approval.")).toHaveCount(0);
      const campaignId = await createCampaignFromLeads(repPage, leads, campaignName);
      await waitForDrafts(repPage, campaignId);
      await requestCampaignApproval(repPage, campaignId);
      await approveCampaignAsAdmin(adminPage, campaignId);
      await skipWeekend(adminPage); // sends are Monday to Friday; this may move the test clock
      await startCampaignSending(repPage, campaignId);

      // 7. The scheduler tick sends the first emails through the fake Microsoft.
      const replier = leads.fullNames[0];
      await expect(async () => {
        await repPage.reload();
        await expect(leadStatusRow(repPage, replier).getByRole("cell").nth(1)).toContainText("Sent");
      }).toPass({ timeout: TICK_TIMEOUT_MS, intervals: [5_000] });
      expect(await sentCount(controls, repMailbox)).toBeGreaterThanOrEqual(1);

      // 8. The prospect replies at Microsoft; the poll finds it and the rep is asked to label it
      //    (no AI key, so it stays unclassified).
      const answer = await controls.post("/__test/reply", {
        data: { mailbox: repMailbox, from_address: leads.emails[0], body: REPLY_TEXT },
      });
      expect(answer.ok()).toBeTruthy();
      const alertName = new RegExp(`Label this reply in campaign ${campaignName}`);
      await (await waitForBellAlert(repPage, alertName, POLL_TIMEOUT_MS)).click();
      await expect(repPage).toHaveURL(/\/replies\/[0-9a-f-]{36}$/);
      const labelPicker = repPage.getByLabel("Label this reply as");
      expect(
        await labelPicker.count(),
        "the reply needs no label: is GROQ_API_KEY set? This journey expects the AI to be off",
      ).toBe(1);
      await expect(repPage.getByText(REPLY_TEXT)).toBeVisible();
      await labelPicker.selectOption({ label: LABEL_CHOICE });
      await repPage.getByRole("button", { name: "Apply label" }).click();
      await repPage.getByRole("alertdialog").getByRole("button", { name: "Apply label" }).click();
      await expect(repPage.getByText("Reply labeled")).toBeVisible();

      // 9. The label stopped that lead's follow-ups; the other leads keep their sequences.
      await repPage.goto(`/campaigns/${campaignId}`);
      await expect(statusPanel(repPage)).toBeVisible();
      await expect(leadStatusRow(repPage, replier).getByRole("cell").nth(2)).toContainText("Cancelled");
      const other = leadStatusRow(repPage, leads.fullNames[1]);
      await expect(other.getByRole("cell").nth(2)).not.toContainText("Cancelled");

      // 10. Admin revokes the mailbox from the Approved list (a reason is required).
      const approvedRow = await approvalsRow(adminPage, repMailbox, "Approved");
      await approvedRow.getByRole("button", { name: "Revoke" }).click();
      const dialog = adminPage.getByRole("dialog");
      await dialog.getByLabel(/^Reason/).fill(REVOKE_REASON);
      await dialog.getByRole("button", { name: "Revoke" }).click();
      await expect(adminPage.getByText(`${repMailbox} was revoked.`)).toBeVisible();

      // 11. The rep is told, My mailboxes shows it with the admin's reason, and the wizard
      //     explains why nothing can be chosen.
      await waitForBellAlert(repPage, /Your mailbox was revoked/);
      await repPage.goto("/mailboxes");
      await expect(mailboxCard(repPage, repMailbox)).toContainText("Revoked");
      await expect(mailboxCard(repPage, repMailbox)).toContainText(REVOKE_REASON);
      await openWizardWithLeads(repPage, leads);
      await expect(repPage.getByText(/revoked your mailbox's approval/)).toBeVisible();

      // 12. Nothing more is sent: the later steps fall due, a scheduler tick passes, and the
      //     fake Microsoft's Sent Items did not grow.
      const sentBefore = await sentCount(controls, repMailbox);
      await advanceClockDays(adminPage, 10);
      await repPage.waitForTimeout(TICK_TIMEOUT_MS / 2);
      expect(await sentCount(controls, repMailbox)).toBe(sentBefore);
      await repPage.goto(`/campaigns/${campaignId}`);
      await expect(
        leadStatusRow(repPage, leads.fullNames[1]).getByRole("cell").nth(2),
      ).not.toContainText("Sent");
    } finally {
      // Cleanup, most disruptive first: the clock, the window, the recipients, the mailboxes.
      await resetClock(adminPage);
      if (originalWindow) await saveSendingWindow(adminPage, originalWindow);
      if (recipientsAdded) {
        await removeTestRecipients(adminPage, leads.emails).catch((error: unknown) => {
          console.warn("Could not clean the test-recipient list; do it by hand.", error);
        });
      }
      for (const address of mailboxesAdded) {
        // Best effort: a cleanup error must not hide the real failure of the journey.
        await deactivateMailbox(adminPage, address).catch((error: unknown) => {
          console.warn(`Could not deactivate ${address}; do it by hand.`, error);
        });
      }
      await controls.post("/__test/reset").catch(() => undefined);
      await controls.dispose();
      await repContext.close();
      await adminContext.close();
    }
  });
});
