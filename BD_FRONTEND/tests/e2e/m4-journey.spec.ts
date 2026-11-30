/**
 * The M4 demo journey in a real browser (task M4-B6 part 2, integration step I3).
 *
 * Needed as the one end-to-end proof that the M4 pieces work together against the real API,
 * worker and database: leads picked on the Leads page become a campaign (wizard, exclusion
 * counts), the draft job writes three-step sequences through the engine wiring, the rep reviews
 * them (edit an AI section, validators run again, regenerate, approve, undo, bulk approve) and
 * the campaign ends approved. Nothing is sent: in M4 "approved" is the end of the line.
 *
 * It needs the full stack (database, API and the WORKER, which runs the draft job), the default
 * content seeded (`python -m app.content.seed_defaults`), an admin account (E2E_ADMIN_*, to import
 * two synthetic leads) and a rep account (E2E_REP_*, only a rep may create a campaign). It runs
 * against the keyless sample engine: start the stack in development WITHOUT GEMINI_API_KEY, or
 * the journey skips itself when it sees real AI drafts (their wording, and so their warnings,
 * cannot be predicted). Every run builds unique names and emails, because re-uploading identical
 * bytes is refused as a duplicate file (D-109).
 *
 * Left out on purpose: the AI outage case (the browser cannot switch the provider off, the
 * backend tests cover it) and any real Gemini call.
 */
import { expect, test } from "@playwright/test";

import { readCredentials, submitLoginForm } from "./helpers";

// The import and the draft job run in the worker; allow time for them before giving up.
const WORKER_TIMEOUT_MS = 90_000;
const SAMPLE_GUIDANCE = "Sample draft (no AI key)";

/** Builds a CSV with two leads at one unique domain, each with a unique job title. */
function buildCsv(run: string) {
  const domain = `m4-${run}.example.com`;
  const leads = [
    { first: "Ada", last: `Lovelace${run}`, title: `Engineer-${run}` },
    { first: "Alan", last: `Turing${run}`, title: `Analyst-${run}` },
  ];
  const rows = [
    ["First Name", "Last Name", "Email", "Title"],
    ...leads.map((l) => [l.first, l.last, `${l.first.toLowerCase()}@${domain}`, l.title]),
  ];
  return {
    filename: `e2e-m4-${run}.csv`,
    content: rows.map((row) => row.join(",")).join("\n") + "\n",
    leads,
  };
}

test.describe("M4 demo journey", () => {
  test("rep: pick leads, create a campaign, review, edit, regenerate, approve, undo, bulk approve", async ({
    page,
  }) => {
    test.setTimeout(WORKER_TIMEOUT_MS * 4);
    const run = Date.now().toString(36);
    const { filename, content, leads } = buildCsv(run);
    const [ada, alan] = leads;
    const adaName = `${ada.first} ${ada.last}`;
    const alanName = `${alan.first} ${alan.last}`;

    // 1. The admin imports the two synthetic leads (the same steps as the earlier journeys).
    await submitLoginForm(page, readCredentials("admin"));
    await expect(page).toHaveURL(/\/leads/);
    await page.goto("/leads/import");
    await page.getByLabel("CSV or XLSX file").setInputFiles({
      name: filename,
      mimeType: "text/csv",
      buffer: Buffer.from(content),
    });
    await page.getByRole("button", { name: "Upload" }).click();
    await expect(page).toHaveURL(/\/leads\/import\/[0-9a-f-]{36}$/);
    await page.getByRole("button", { name: "Continue" }).click();
    await page.getByRole("button", { name: "Save mapping" }).click();
    await page.getByRole("button", { name: "Continue" }).click();
    await page.getByRole("button", { name: "Start import" }).click();
    await page.getByRole("link", { name: "View the full report" }).click({
      timeout: WORKER_TIMEOUT_MS,
    });
    await page.getByRole("button", { name: "Sign out" }).click();

    // 2. The rep finds both leads by their unique job titles and ticks them.
    await submitLoginForm(page, readCredentials("rep"));
    await expect(page).toHaveURL(/\/leads/);
    for (const lead of leads) {
      await page.getByRole("textbox", { name: /^Job title/ }).fill(lead.title);
      await page.getByRole("button", { name: "Add job title" }).click();
    }
    await page.getByRole("button", { name: "Apply filters" }).click();
    await expect(page.getByRole("link", { name: adaName })).toBeVisible();
    await expect(page.getByRole("link", { name: alanName })).toBeVisible();
    await page.getByRole("checkbox", { name: "Select all leads on this page" }).check();
    await expect(page.getByRole("status")).toContainText("2 selected");

    // 3. Add them to a campaign: the wizard shows the selection, then the exclusion counts.
    await page.getByRole("button", { name: "Add to campaign" }).click();
    await expect(page).toHaveURL(/\/campaigns\/new$/);
    await expect(page.getByText(/2 leads selected on the Leads page/)).toBeVisible();
    await page.getByLabel("Campaign name").fill(`E2E campaign ${run}`);
    await page.getByRole("button", { name: /Create draft/ }).click();
    await expect(page.getByRole("heading", { name: "New campaign: review" })).toBeVisible();
    await page.getByRole("button", { name: "Submit for drafting" }).click();
    await expect(page).toHaveURL(/\/campaigns\/[0-9a-f-]{36}$/);

    // 4. The worker drafts both sequences; the campaign then waits for review.
    await expect(page.getByText("Awaiting review")).toBeVisible({ timeout: WORKER_TIMEOUT_MS });
    await page.getByRole("link", { name: "Review the drafts" }).click();
    await expect(page.getByRole("heading", { name: /Ready \(2\)/ })).toBeVisible();

    // 5. Open the first sequence. Real AI drafts cannot be predicted, so skip when not sampled.
    await page.getByRole("link", { name: "Open" }).first().click();
    await expect(page).toHaveURL(/\/review\/[0-9a-f-]{36}$/);
    await expect(page.getByRole("heading", { name: "Writing guidance applied" })).toBeVisible();
    const sampled = await page.getByText(SAMPLE_GUIDANCE).count();
    test.skip(sampled === 0, "Real AI drafts present: run this journey without GEMINI_API_KEY.");
    const sequenceUrl = page.url();
    for (const step of ["First email", "Follow-up 1", "Follow-up 2"]) {
      await expect(page.getByRole("article", { name: step })).toBeVisible();
    }

    // 6. Fixed parts cannot be edited: only AI sections have a text box.
    const firstEmail = page.getByRole("article", { name: "First email" });
    await expect(firstEmail.getByLabel("Signature")).toHaveCount(0);
    await expect(firstEmail.getByLabel("Greeting")).toHaveCount(0);

    // 7. Edit an AI section: the server rebuilds the text and the checks run again.
    const opening = firstEmail.getByLabel("Opening");
    await opening.fill("I read about your team and wanted to reach out.");
    await firstEmail.getByRole("button", { name: "Save changes" }).click();
    await expect(page.getByText("Saved. The checks ran again.")).toBeVisible();
    await expect(firstEmail.getByText("I read about your team and wanted to reach out.")).toBeVisible();
    await expect(firstEmail.getByText("Opt-out and eligibility")).toBeVisible();

    // 8. Regenerate: the worker writes the sequence again and it returns to Ready.
    await page.getByLabel(/Guidance for the rewrite/).fill("keep it short");
    await page.getByRole("button", { name: "Regenerate" }).click();
    await expect(page.getByText("The emails are being written.")).toBeVisible();
    await expect(page.getByText("Ready", { exact: true })).toBeVisible({
      timeout: WORKER_TIMEOUT_MS,
    });

    // 9. Approve, undo the approval, approve again.
    await page.getByRole("button", { name: "Approve", exact: true }).click();
    await expect(page.getByText("Approved.", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Undo approval" }).click();
    await expect(page.getByText("Approval undone.")).toBeVisible();
    await page.getByRole("button", { name: "Approve", exact: true }).click();
    await expect(page.getByText("Approved.", { exact: true })).toBeVisible();

    // 10. Bulk approve the other (clean) sequence: the list is shown first, then confirmed.
    await page.goto(sequenceUrl.replace(/\/review\/.*/, "/review"));
    await expect(page.getByRole("heading", { name: /Approved \(1\)/ })).toBeVisible();
    await page.getByRole("button", { name: /^Select all \d+ clean$/ }).click();
    await page.getByRole("button", { name: /^Approve selected/ }).click();
    const confirm = page.getByRole("group", { name: "Confirm bulk approval" });
    await expect(confirm).toBeVisible();
    await confirm.getByRole("button", { name: "Confirm approval" }).click();
    await expect(page.getByText(/Approved 1 sequence\./)).toBeVisible();
    await expect(page.getByRole("heading", { name: /Approved \(2\)/ })).toBeVisible();

    // 11. Every sequence is decided, so the campaign is approved. Nothing was sent.
    await page.getByRole("link", { name: "Campaigns" }).click();
    await page.getByRole("link", { name: `E2E campaign ${run}` }).click();
    await expect(page.getByText("Approved", { exact: true }).first()).toBeVisible();
  });
});
