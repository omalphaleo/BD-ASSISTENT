/**
 * Shared steps for the M4, M5 and M6 browser journeys (tasks M5-A11 and M6-B8).
 *
 * Needed so the journeys import leads, build a campaign, wait for the drafts, request approval per lead and
 * move the admin test clock the same way, instead of copying those screens' steps into each spec.
 * The M6 journey adds the mailbox, sending window, start-sending and Simulate reply steps at the end.
 * They only drive the screens a person would use; no rule lives here (the server decides).
 * Every function needs the full stack: database, API and the WORKER (it runs the import and the
 * drafting job), with APP_ENV=development and no Gemini key so the sample engine writes the drafts.
 */
import { expect, type Page } from "@playwright/test";

import { submitLoginForm, type Credentials } from "./helpers";

/** The import and the drafting both run in the worker; allow time for them before giving up. */
export const JOB_TIMEOUT_MS = 90_000;

/** The scheduler tick runs once a minute and then queues one send job per due email. */
export const TICK_TIMEOUT_MS = 180_000;

/** The zone the sending window is read in until an admin changes it (`sending.default_timezone`). */
const DEFAULT_SENDING_ZONE = "Asia/Kolkata";

/** Number of leads each journey imports (one company each, so no company cap gets in the way). */
export const LEAD_COUNT = 3;

export type JourneyLeads = {
  filename: string;
  content: string;
  /** The one job title all three leads share; the Leads page filter finds exactly these. */
  title: string;
  /** Full names as the screens show them, in the order of the CSV. */
  fullNames: string[];
  /** Work emails, in the same order as `fullNames`. */
  emails: string[];
};

/**
 * Builds a unique synthetic CSV of three leads at three different companies.
 *
 * Every run needs its own bytes (re-uploading identical content is refused as a duplicate file,
 * D-109) and its own names, because earlier runs leave their leads behind in the test database.
 */
export function buildJourneyLeads(run: string): JourneyLeads {
  const title = `Prospect-${run}`;
  const people = [
    ["Ada", `Lovelace${run}`, `ada@acme-${run}-a.example.com`],
    ["Alan", `Turing${run}`, `alan@acme-${run}-b.example.com`],
    ["Grace", `Hopper${run}`, `grace@acme-${run}-c.example.com`],
  ];
  const rows = [["First Name", "Last Name", "Email", "Title"], ...people.map((p) => [...p, title])];
  return {
    filename: `e2e-journey-${run}.csv`,
    content: rows.map((row) => row.join(",")).join("\n") + "\n",
    title,
    fullNames: people.map(([first, last]) => `${first} ${last}`),
    emails: people.map(([, , email]) => email),
  };
}

/** Signs in through the form and waits for the Leads page, the landing page after login. */
export async function loginAs(page: Page, credentials: Credentials): Promise<void> {
  await submitLoginForm(page, credentials);
  await expect(page).toHaveURL(/\/(leads|dashboard)/);
}

/** Uploads the CSV and runs the import wizard to its report (the same steps as the M3 journey). */
export async function importLeads(page: Page, leads: JourneyLeads): Promise<void> {
  await page.goto("/leads/import");
  await page.getByLabel("CSV or XLSX file").setInputFiles({
    name: leads.filename,
    mimeType: "text/csv",
    buffer: Buffer.from(leads.content),
  });
  await page.getByRole("button", { name: "Upload" }).click();
  await expect(page).toHaveURL(/\/leads\/import\/[0-9a-f-]{36}$/);
  // The separate profile step is gone: the mapping screen opens right after the upload, and its
  // Continue button stays disabled until the mapping is saved.
  await expect(page.getByRole("heading", { name: "Map the columns" })).toBeVisible();
  await page.getByRole("button", { name: "Save mapping" }).click();
  // A clean save offers to create a source profile; decline it so the offer does not cover Continue.
  await page.getByRole("button", { name: "Not now" }).click();
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("heading", { name: "Preview and estimate" })).toBeVisible();
  await page.getByRole("button", { name: "Start import" }).click();
  await expect(page.getByRole("heading", { name: "Import progress" })).toBeVisible();
  // The report replaces the progress card by itself when the worker finishes (T-271).
  await expect(page.getByRole("heading", { name: "Import report", level: 2 })).toBeVisible({
    timeout: JOB_TIMEOUT_MS,
  });
}

/**
 * Finds the three imported leads on the Leads page, adds them to a new campaign and submits it
 * for drafting. Returns the campaign id taken from the campaign page address.
 */
export async function createCampaignFromLeads(
  page: Page,
  leads: JourneyLeads,
  campaignName: string,
): Promise<string> {
  await page.goto("/leads");
  await expect(page.getByRole("heading", { name: "Leads", level: 1 })).toBeVisible();
  // Job title is a foldable section inside the "Filter by" panel: open both.
  await page.getByRole("button", { name: "Filter by" }).click();
  await page.getByRole("button", { name: /^Job title/ }).click();
  await page.getByRole("textbox", { name: /^Job title/ }).fill(leads.title);
  await page.getByRole("textbox", { name: /^Job title/ }).press("Enter"); // T-258: no Add button
  await page.getByRole("button", { name: "Apply filters" }).click();
  await expect(page.getByRole("link", { name: leads.fullNames[0] })).toBeVisible();
  await page.getByLabel("Select all leads on this page").check();
  await expect(page.getByText(`${LEAD_COUNT} selected`)).toBeVisible();
  await page.getByRole("button", { name: "Add to campaign" }).click();

  await expect(page.getByRole("heading", { name: "New campaign", level: 1 })).toBeVisible();
  await page.getByLabel("Campaign name").fill(campaignName);
  await page.getByRole("button", { name: "Create draft and see the leads" }).click();
  await expect(page.getByRole("heading", { name: "New campaign: review" })).toBeVisible();
  await page.getByRole("button", { name: "Submit for drafting" }).click();
  await expect(page).toHaveURL(/\/campaigns\/[0-9a-f-]{36}$/);
  return page.url().split("/").pop() as string;
}

/** Opens the review queue of the campaign and waits until all three sequences are written. */
export async function waitForDrafts(page: Page, campaignId: string): Promise<void> {
  await page.goto(`/review?campaign=${campaignId}`);
  await expect(async () => {
    await page.reload();
    // The review queue shows one panel per campaign with a count pill per status ("3 Ready"),
    // so all sequences are written when every lead is Ready (none still Generating or stuck).
    await expect(page.getByText(`${LEAD_COUNT} Ready`)).toBeVisible();
    await expect(page.getByText(/\d+ Generating/)).toHaveCount(0);
  }).toPass({ timeout: JOB_TIMEOUT_MS, intervals: [3_000] });
}

/**
 * Requests approval for every lead of the campaign from its Leads table, as the rep (T-224).
 *
 * Approval is per lead: the rep opens the campaign page and presses "Request approval" on each
 * Ready lead row (the button then stays disabled until the admin decides). The admin approves each
 * lead on its review page (not driven here). A sequence stuck in "Needs attention" fails the step
 * with a clear message instead of hanging.
 */
export async function requestCampaignApproval(page: Page, campaignId: string): Promise<void> {
  await page.goto(`/review?campaign=${campaignId}`);
  await expect(page.getByText(/\d+ Needs attention/)).toHaveCount(0);
  await page.goto(`/campaigns/${campaignId}`);
  // The per-lead buttons are gone: one button asks for the whole campaign at once.
  await page.getByRole("button", { name: "Request approval for full campaign" }).click();
  await expect(page.getByText(`Approval requested for ${LEAD_COUNT} leads.`)).toBeVisible();
}

/**
 * Admin: approves every lead of the campaign at once with "Approve all". Needed because the rep's
 * "Schedule Sending" only appears once every active lead is Approved.
 */
export async function approveCampaignAsAdmin(adminPage: Page, campaignId: string): Promise<void> {
  await adminPage.goto(`/campaigns/${campaignId}`);
  await adminPage.getByRole("button", { name: "Approve all" }).click();
  await expect(adminPage.getByText(`Approved ${LEAD_COUNT} leads.`)).toBeVisible();
}

/** Where the API lives, as the browser (and therefore Playwright) reaches it. */
function apiBaseUrl(): string {
  return process.env.E2E_API_BASE_URL ?? process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";
}

/**
 * Reads the test clock's current time through the admin's own session (GET /test-clock).
 *
 * Needed because the clock only moves forward and the sending window is Monday to Friday: the
 * journey has to know what day the app believes it is. `page` must be signed in as the admin.
 */
export async function readClockTime(page: Page): Promise<Date> {
  const response = await page.request.get(`${apiBaseUrl()}/test-clock`);
  expect(response.ok(), "GET /test-clock should work for the admin").toBeTruthy();
  const state = (await response.json()) as { current_time: string };
  return new Date(state.current_time);
}

/** True when the instant falls on a Saturday or Sunday in the sending zone. */
export function isWeekendInSendingZone(instant: Date): boolean {
  const weekday = new Intl.DateTimeFormat("en-US", {
    weekday: "short",
    timeZone: DEFAULT_SENDING_ZONE,
  }).format(instant);
  return weekday === "Sat" || weekday === "Sun";
}

/**
 * Moves the clock forward one day at a time until the app's "today" is a weekday, so no send is
 * held back as "outside the sending window" for a reason the journey is not testing.
 */
export async function skipWeekend(adminPage: Page): Promise<void> {
  await adminPage.goto("/dev-testing/test-clock");
  for (let guard = 0; guard < 3; guard += 1) {
    if (!isWeekendInSendingZone(await readClockTime(adminPage))) return;
    await adminPage.getByRole("button", { name: "+1 day" }).click();
    await expect(adminPage.getByText(/The clock moved forward by/)).toBeVisible();
  }
}

/** Advances the clock by whole days on the admin screen, then skips a weekend if it landed on one. */
export async function advanceClockDays(adminPage: Page, days: number): Promise<void> {
  await adminPage.goto("/dev-testing/test-clock");
  const form = adminPage.getByRole("form", { name: "Custom advance" });
  await form.getByLabel("Days").fill(String(days));
  await form.getByRole("button", { name: "Advance" }).click();
  await expect(adminPage.getByText(/The clock moved forward by/)).toBeVisible();
  await skipWeekend(adminPage);
}

/** Puts the clock back to real time (cleanup; a shifted clock would confuse the next run). */
export async function resetClock(adminPage: Page): Promise<void> {
  await adminPage.goto("/dev-testing/test-clock");
  const reset = adminPage.getByRole("button", { name: "Reset to real time" });
  // The button is disabled while the clock is not shifted, so there is nothing to undo.
  if (await reset.isDisabled()) return;
  await reset.click();
  await adminPage.getByRole("button", { name: "Yes, reset" }).click();
  await expect(adminPage.getByText("The clock is back to real time.")).toBeVisible();
}

// --- Steps added for the M6 reply journey (task M6-B8) ---------------------------------------

/** The two sending-window fields the M6 journey opens all day, by their visible label. */
const WINDOW_LABELS = ["Start Time", "End Time"] as const;

/** The sending window as the Sending limits form shows it: [start, end] as "HH:MM" text. */
export type SendingWindow = readonly [string, string];

/**
 * Reads the sending window from the admin's Sending limits form (`adminPage` must be the admin).
 *
 * Needed so the journey can open the window all day, and put the admin's own values back after.
 */
export async function readSendingWindow(adminPage: Page): Promise<SendingWindow> {
  await adminPage.goto("/admin/limits");
  const form = adminPage.getByRole("form", { name: "Sending limits" });
  await expect(form).toBeVisible();
  return [
    await form.getByLabel(WINDOW_LABELS[0], { exact: true }).inputValue(),
    await form.getByLabel(WINDOW_LABELS[1], { exact: true }).inputValue(),
  ];
}

/** Saves the sending window through the Sending limits form (the other limits stay as they are). */
export async function saveSendingWindow(adminPage: Page, window: SendingWindow): Promise<void> {
  await adminPage.goto("/admin/limits");
  const form = adminPage.getByRole("form", { name: "Sending limits" });
  await expect(form).toBeVisible();
  await form.getByLabel(WINDOW_LABELS[0], { exact: true }).fill(window[0]);
  await form.getByLabel(WINDOW_LABELS[1], { exact: true }).fill(window[1]);
  await form.getByRole("button", { name: "Save limits" }).click();
  await expect(adminPage.getByText("The sending limits were saved.")).toBeVisible();
}

/**
 * Adds an active mailbox owned by the rep, so the rep's campaign has an account to send from.
 *
 * Fails with a clear message when the rep already has an active mailbox (a campaign needs
 * exactly one), instead of hanging later.
 */
export async function addRepMailbox(
  adminPage: Page,
  repEmail: string,
  mailboxAddress: string,
): Promise<void> {
  await adminPage.goto("/admin/mailboxes");
  const mailboxes = adminPage.getByRole("region", { name: "All Mailboxes", exact: true });
  await expect(mailboxes).toBeVisible();
  const otherActive = mailboxes
    .getByRole("row")
    .filter({ hasText: repEmail })
    .filter({ hasNotText: /Inactive/ });
  expect(
    await otherActive.count(),
    "the rep already has an active mailbox: deactivate it first (a campaign needs exactly one)",
  ).toBe(0);
  // The manual form is collapsed under a summary (T-548).
  await mailboxes.getByText("Add a mailbox manually").click();
  const addForm = adminPage.getByRole("form", { name: "Add a mailbox" });
  await addForm.getByLabel("Address").fill(mailboxAddress);
  await addForm.getByLabel("Owner").selectOption({ label: repEmail });
  await addForm.getByRole("button", { name: "Add mailbox" }).click();
  await expect(mailboxes.getByRole("row").filter({ hasText: mailboxAddress })).toBeVisible();
}

/** Deactivates a mailbox the journey added (cleanup, so the next run can add its own). */
export async function deactivateMailbox(adminPage: Page, mailboxAddress: string): Promise<void> {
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

/**
 * Starts sending an approved campaign from its page, as the rep (the same steps as the M5 journey).
 *
 * "Start now" is offered inside the sending window; outside it the first slot is picked instead.
 */
export async function startCampaignSending(repPage: Page, campaignId: string): Promise<void> {
  await repPage.goto(`/campaigns/${campaignId}`);
  await repPage.getByRole("button", { name: "Schedule Sending" }).click();
  await expect(repPage.getByRole("region", { name: "Launch campaign" })).toBeVisible();
  await expect(repPage.getByRole("radio").first()).toBeVisible();
  if ((await repPage.getByRole("radio", { name: "Start now" }).count()) === 0) {
    await repPage.getByRole("radio").first().click();
  }
  await repPage.getByRole("button", { name: /Start Sending Now|Schedule Sending/ }).click();
  await expect(repPage.getByText(`Sending started: ${LEAD_COUNT} leads sending`)).toBeVisible();
}

/** The "Status per lead" block of the campaign page. */
export function statusPanel(page: Page) {
  return page.getByRole("heading", { name: "Status per lead" }).locator("xpath=..");
}

/** One lead's row in the status table; its cells are: lead, first email, follow-up 1, follow-up 2. */
export function leadStatusRow(page: Page, fullName: string) {
  return statusPanel(page).getByRole("row").filter({ hasText: fullName });
}

/**
 * Types a reply to one sent email on the admin's Simulate reply screen and submits it.
 *
 * The email is picked by recipient and campaign name, because the picker lists the 50 newest
 * sent emails of every campaign. `adminPage` must be the admin (Simulate reply is admin only).
 */
export async function simulateReplyTo(
  adminPage: Page,
  target: { recipientName: string; campaignName: string; text: string },
): Promise<void> {
  await adminPage.goto("/dev-testing/simulate-reply");
  await adminPage.getByLabel("Campaign").selectOption({ label: target.campaignName });
  const picker = adminPage.getByLabel("Email to reply to");
  const option = picker
    .locator("option")
    .filter({ hasText: `${target.recipientName} · ${target.campaignName} · First email` });
  await expect(option).toHaveCount(1);
  await picker.selectOption((await option.getAttribute("value")) as string);
  await adminPage.getByLabel(/^Reply text/).fill(target.text);
  await adminPage.getByRole("button", { name: "Simulate reply" }).click();
  await expect(adminPage.getByText("Reply stored.")).toBeVisible();
}
