/**
 * The M3 demo journey in a real browser (task M3-B7 Part 2, integration step I3).
 *
 * Needed as the one end-to-end proof that the two M3 workstreams work together against the real
 * API, worker and database: W1 (search, filters, saved segments, CSV export, eligibility) and
 * W2 (lead page, flags, owner assignment, eligibility panel, erase). It imports a small synthetic
 * CSV, searches and filters, saves and re-applies a segment, opens a lead, checks the eligibility
 * panel, sets the Qualified flag and sees the panel change, assigns an owner, exports the CSV and
 * erases the lead. The natural-language search is left out on purpose: the AI cannot be switched
 * to a fake from the browser, and a real call needs a Gemini key.
 *
 * It needs the full stack (database, API and the WORKER, which runs the import job) and an
 * existing admin test account (E2E_ADMIN_*): an admin may import, assign, export and erase. Every
 * run builds unique names, titles and emails, because re-uploading identical bytes is refused as
 * a duplicate file (D-109) and earlier runs leave their leads behind. The journey erases only the
 * lead it created; the two other imported leads stay in the test database.
 */
import { readFileSync } from "node:fs";

import { expect, test } from "@playwright/test";

import { readCredentials, submitLoginForm } from "./helpers";

// The import runs in the worker; allow time for it before giving up.
const IMPORT_TIMEOUT_MS = 90_000;

/** Builds the CSV: 3 new leads at one unique domain; the title of the first one is unique too. */
function buildCsv(run: string): {
  filename: string;
  content: string;
  title: string;
  email: string;
  fullName: string;
} {
  const domain = `acme-${run}.example.com`;
  const title = `Engineer-${run}`; // the one search term that finds only the first lead
  const email = `ada@${domain}`;
  const rows = [
    ["First Name", "Last Name", "Email", "Title"],
    ["Ada", `Lovelace${run}`, email, title],
    ["Alan", `Turing${run}`, `alan@${domain}`, `Analyst-${run}`],
    ["Grace", `Hopper${run}`, `grace@${domain}`, `Admiral-${run}`],
  ];
  return {
    filename: `e2e-demo-${run}.csv`,
    content: rows.map((row) => row.join(",")).join("\n") + "\n",
    title,
    email,
    fullName: `Ada Lovelace${run}`,
  };
}

test.describe("M3 demo journey", () => {
  test("admin: import, search, segment, lead page, eligibility, flag, owner, export, erase", async ({
    page,
  }) => {
    test.setTimeout(IMPORT_TIMEOUT_MS * 3);
    const run = Date.now().toString(36);
    const { filename, content, title, email, fullName } = buildCsv(run);
    const admin = readCredentials("admin");

    await submitLoginForm(page, admin);
    await expect(page).toHaveURL(/\/leads/);

    // 1. Import the three leads (the same steps as the import journey).
    await page.goto("/leads/import");
    await page.getByLabel("CSV or XLSX file").setInputFiles({
      name: filename,
      mimeType: "text/csv",
      buffer: Buffer.from(content),
    });
    await page.getByRole("button", { name: "Upload" }).click();
    await expect(page).toHaveURL(/\/leads\/import\/[0-9a-f-]{36}$/);
    await page.getByRole("button", { name: "Continue" }).click();
    await expect(page.getByRole("heading", { name: "Map the columns" })).toBeVisible();
    await page.getByRole("button", { name: "Save mapping" }).click();
    await page.getByRole("button", { name: "Continue" }).click();
    await expect(page.getByRole("heading", { name: "Preview and estimate" })).toBeVisible();
    await page.getByRole("button", { name: "Start import" }).click();
    await expect(page.getByRole("heading", { name: "Import progress" })).toBeVisible();
    // The report replaces the progress card by itself when the worker finishes (T-271).
    await expect(page.getByRole("heading", { name: "Import report", level: 2 })).toBeVisible({
      timeout: IMPORT_TIMEOUT_MS,
    });

    // 2. Search and filter: the unique job title finds only the first lead.
    await page.goto("/leads");
    await expect(page.getByRole("heading", { name: "Leads", level: 1 })).toBeVisible();
    // Job title is a row of the cascading Filter by menu (T-227): open the menu, then the row.
    await page.getByRole("button", { name: "Filter by" }).click();
    await page.getByRole("menuitem", { name: /^Job title/ }).click();
    await page.getByRole("textbox", { name: /^Job title/ }).fill(title);
    await page.getByRole("textbox", { name: /^Job title/ }).press("Enter"); // T-258: no Add button
    await page.getByRole("button", { name: "Apply filters" }).click();
    await expect(page.getByRole("link", { name: fullName })).toBeVisible();
    await expect(page.getByRole("link", { name: `Alan Turing${run}` })).toHaveCount(0);
    await expect(page.getByText(/\b1 leads match/)).toBeVisible();

    // 3. Save the applied filters as a segment, clear them, then apply the segment again.
    const segmentName = `E2E segment ${run}`;
    await page.getByRole("textbox", { name: /Segment name/ }).fill(segmentName);
    await page.getByRole("button", { name: "Save current filters" }).click();
    await expect(page.getByText(segmentName)).toBeVisible();
    await page.getByRole("button", { name: "Clear all" }).click();
    // The unfiltered list is long and sorted by last name, so the new leads are not on page 1:
    // check that the "1 leads match" counter is gone, not that a particular row is visible.
    await expect(page.getByText(/\b1 leads match/)).toHaveCount(0);
    await page.getByRole("button", { name: `Apply segment ${segmentName}` }).click();
    await expect(page.getByText(/\b1 leads match/)).toBeVisible();
    await expect(page.getByRole("link", { name: fullName })).toBeVisible();
    await expect(page.getByRole("link", { name: `Alan Turing${run}` })).toHaveCount(0);

    // 4. Export the CSV of the applied filter: it holds this lead and none of the others.
    const downloadPromise = page.waitForEvent("download");
    await page.getByRole("button", { name: "Export CSV" }).click();
    const download = await downloadPromise;
    expect(download.suggestedFilename()).toMatch(/\.csv$/);
    const exported = readFileSync(await download.path(), "utf-8");
    expect(exported).toContain(email);
    expect(exported).not.toContain(`alan@acme-${run}.example.com`);

    // 5. Open the lead: a freshly imported lead may be contacted.
    await page.getByRole("link", { name: fullName }).click();
    await expect(page).toHaveURL(/\/leads\/[0-9a-f-]{36}$/);
    const leadUrl = page.url();
    await expect(page.getByRole("heading", { name: fullName, level: 1 })).toBeVisible();
    const panel = page.getByRole("region", { name: "Can this lead be contacted?" });
    await expect(panel.getByText("May be contacted.", { exact: true })).toBeVisible();

    // 6. Set the Qualified flag: the panel asks the server again and now lists the reason.
    // The box only flips once the server has saved the flag, so click and wait for the visible
    // result instead of asking Playwright to verify the box state immediately.
    await page.getByRole("checkbox", { name: /Qualified/ }).click();
    await expect(panel.getByText("Not eligible to be contacted:")).toBeVisible();
    await expect(panel.getByText("Marked as qualified or handed off to sales.")).toBeVisible();
    await expect(page.getByRole("checkbox", { name: /Qualified/ })).toBeChecked();
    await expect(panel.getByText("May be contacted.", { exact: true })).toHaveCount(0);

    // 7. Assign the lead to the admin (the owner list holds the active users who may own leads).
    await page.getByLabel("Assign to").selectOption({ label: admin.email });
    await page.getByRole("button", { name: "Assign", exact: true }).click();
    await expect(page.locator('section[aria-label="Owner"] > p').first()).toHaveText(admin.email);

    // 8. Erase the lead: a reason and a second click, then nothing is left behind.
    await page.getByRole("button", { name: "Erase this lead…" }).click();
    await page.getByLabel("Reason (do not include personal details)").fill("E2E demo journey");
    await page.getByRole("button", { name: "Confirm erase" }).click();
    await expect(page.getByRole("heading", { name: "Lead erased" })).toBeVisible();
    await expect(page.getByText(/Erased the lead and \d+ related records?\./)).toBeVisible();

    // 9. The erased lead's page now says it no longer exists. Next.js adds its own empty
    // role="alert" route announcer to every page, so pick the alert that carries the message.
    await page.goto(leadUrl);
    await expect(
      page.getByRole("alert").filter({ hasText: "no longer exists" }),
    ).toBeVisible();
  });
});