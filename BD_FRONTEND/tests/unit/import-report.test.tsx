/**
 * Tests for the import report screen, the change list and their helpers (task M2-A5 UI).
 *
 * Needed so the report keeps showing exactly what the server returns (totals, reason-coded
 * failures), pages the change list, saves the CSV only from a real file answer, shows the
 * server's refusal (for example "not finished"), and never renders uploaded text as markup. The
 * generated API functions are faked; data is synthetic.
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ImportChangesList from "@/components/import/ImportChangesList";
import ImportReport from "@/components/import/ImportReport";
import { pageCount, reasonText, saveCsvResult, valueText } from "@/lib/import/report";

const mocks = vi.hoisted(() => ({
  duplicates: vi.fn(),
  quarantine: vi.fn(),
  report: vi.fn(),
  changes: vi.fn(),
  rowsCsv: vi.fn(),
}));

// The report's cards link to /leads with router.push; there is no Next.js app router in a test.
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/lib/api-client", () => ({
  listQuarantineQuarantineGet: mocks.quarantine,
  listDuplicatesDuplicatesGet: mocks.duplicates,
  markNotDuplicateDuplicatesCandidateIdNotDuplicatePost: vi.fn(),
  mergeDuplicateDuplicatesCandidateIdMergePost: vi.fn(),
  fixQuarantineRecordQuarantineRecordIdPatch: vi.fn(),
  releaseQuarantineRecordQuarantineRecordIdReleasePost: vi.fn(),
  discardQuarantineRecordQuarantineRecordIdDiscardPost: vi.fn(),
}));
vi.mock("@/lib/api/sdk.gen", () => ({
  getImportReportImportsImportIdReportGet: mocks.report,
  getImportChangesImportsImportIdChangesGet: mocks.changes,
  downloadRowsImportsImportIdDownloadRowsCsvGet: mocks.rowsCsv,
}));

const REPORT = {
  status: "completed",
  filename: "leads.csv",
  row_count: 10,
  received: 10,
  imported: 5,
  updated: 2,
  unchanged: 1,
  duplicates_found: 0,
  quarantined: 1,
  rejected: 1,
  failure_reasons: [
    { code: "personal_email_only", count: 1 },
    { code: "ingest_error", count: 1 },
  ],
  changes_total: 2,
};

function changesPage(page: number, total: number) {
  return {
    total,
    page,
    page_size: 50,
    items: [
      {
        person_id: `p${page}`,
        name: `Lead on page ${page}`,
        email: "lead@example.com",
        changes: [{ field: "title", label: "Job title", old: null, new: "<b>CTO</b>" }],
      },
    ],
  };
}

beforeEach(() => {
  vi.resetAllMocks();
  // Rows of this import still waiting: none by default (tests that need rows override it).
  mocks.quarantine.mockResolvedValue({
    data: { items: [], total: 0, limit: 25, offset: 0 },
    response: { status: 200 },
  });
  mocks.duplicates.mockResolvedValue({
    data: { items: [], total: 0, limit: 25, offset: 0 },
    response: { status: 200 },
  });
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:x"), revokeObjectURL: vi.fn() }));
});

describe("report helpers", () => {
  it("words reason codes and empty values", () => {
    expect(reasonText("ingest_error")).toBe("Unexpected error while processing the row");
    expect(reasonText("personal_email_only")).toBe("personal email only");
    // Bounce suppression on re-import: shown exactly as "previously bounced".
    expect(reasonText("previously_bounced")).toBe("previously bounced");
    expect(valueText(null)).toBe("(empty)");
    expect(valueText("")).toBe("(empty)");
    expect(valueText(0)).toBe("0");
    expect(valueText(false)).toBe("false");
  });

  it("counts pages, with at least one", () => {
    expect(pageCount(0, 50)).toBe(1);
    expect(pageCount(50, 50)).toBe(1);
    expect(pageCount(51, 50)).toBe(2);
  });

  it("saves only a real file and otherwise returns the server's message", () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    expect(saveCsvResult({ data: new Blob(["a"]) }, "i1", "changes")).toBeNull();
    expect(click).toHaveBeenCalledOnce();

    const refused = saveCsvResult(
      { error: { detail: "The report is available when the import has finished." }, response: { status: 409 } as Response },
      "i1",
      "changes",
    );
    expect(refused).toBe("The report is available when the import has finished.");
    expect(click).toHaveBeenCalledOnce();
  });
});

describe("ImportReport", () => {
  it("shows the totals and the reason table from the server", async () => {
    mocks.report.mockResolvedValue({ data: REPORT, response: { status: 200 } });
    mocks.changes.mockResolvedValue({ data: changesPage(1, 2), response: { status: 200 } });
    render(<ImportReport importId="i1" />);

    // Each total is a value (dd) with its label (dt) in the same box (StatGrid, T-177).
    const newLeads = (await screen.findByText("New leads")).closest("[data-stat]");
    expect(newLeads).toHaveTextContent("5");
    expect(screen.getByText("Rows received").closest("[data-stat]")).toHaveTextContent("10");
    expect(screen.getByText("personal email only")).toBeInTheDocument();
    expect(screen.getByText("Unexpected error while processing the row")).toBeInTheDocument();
    expect(screen.getByText("Completed")).toBeInTheDocument();
  });

  it("shows the server's message when the import has not finished", async () => {
    mocks.report.mockResolvedValue({
      error: { detail: "The report is available when the import has finished." },
      response: { status: 409 },
    });
    render(<ImportReport importId="i1" />);

    expect(await screen.findByRole("alert")).toHaveTextContent("has finished");
    expect(screen.getByRole("link", { name: "← Back to import" })).toBeInTheDocument();
  });

  it("inline (right after the import finishes): the report loads by itself, with no back link", async () => {
    // T-271: the progress view mounts the report inline; it is already the import's page.
    mocks.report.mockResolvedValue({ data: REPORT, response: { status: 200 } });
    render(<ImportReport importId="i1" inline />);

    expect(await screen.findByRole("heading", { name: "Import report" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "← Back to import" })).not.toBeInTheDocument();
  });

  it("warns that a failed import covers only the rows handled so far", async () => {
    mocks.report.mockResolvedValue({ data: { ...REPORT, status: "failed" }, response: { status: 200 } });
    mocks.changes.mockResolvedValue({ data: changesPage(1, 2), response: { status: 200 } });
    render(<ImportReport importId="i1" />);

    expect(await screen.findByRole("alert")).toHaveTextContent("only the rows handled so far");
  });

  it("downloads only the clicked metric's rows as a blob and shows a refusal", async () => {
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    mocks.report.mockResolvedValue({ data: REPORT, response: { status: 200 } });
    mocks.changes.mockResolvedValue({ data: changesPage(1, 2), response: { status: 200 } });
    mocks.rowsCsv.mockResolvedValueOnce({ data: new Blob(["x"]), response: { status: 200 } });
    mocks.rowsCsv.mockResolvedValueOnce({ error: { detail: "Import not found" }, response: { status: 404 } });
    // One quarantined row of this import is still waiting, so its card (and icon) is live.
    mocks.quarantine.mockResolvedValue({
      data: { items: [], total: 1, limit: 25, offset: 0 },
      response: { status: 200 },
    });
    render(<ImportReport importId="i1" />);
    await waitFor(() => expect(screen.getByText("Quarantined").closest("[data-stat]")).toHaveTextContent("1"));

    fireEvent.click(await screen.findByRole("button", { name: "Download Quarantined CSV" }));
    await waitFor(() => expect(mocks.rowsCsv).toHaveBeenCalledTimes(1));
    expect(mocks.rowsCsv.mock.calls[0][0]).toMatchObject({
      path: { import_id: "i1" },
      query: { type: "quarantined" },
      parseAs: "blob",
    });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Download the rejected rows as CSV" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Import not found");
    expect(mocks.rowsCsv.mock.calls[1][0]).toMatchObject({ query: { type: "rejected" } });
  });

  it("the Quarantined card opens only this import's rows, with a way back and an empty state", async () => {
    mocks.report.mockResolvedValue({ data: REPORT, response: { status: 200 } });
    mocks.changes.mockResolvedValue({ data: changesPage(1, 2), response: { status: 200 } });
    mocks.quarantine.mockResolvedValue({
      data: { items: [], total: 1, limit: 25, offset: 0 },
      response: { status: 200 },
    });
    render(<ImportReport importId="i1" />);

    fireEvent.click(await screen.findByRole("button", { name: "Show the quarantined rows of this import" }));

    expect(await screen.findByText("Quarantined from leads.csv: 1")).toBeInTheDocument();
    // The list is asked for this import only.
    await waitFor(() =>
      expect(mocks.quarantine).toHaveBeenCalledWith({
        query: expect.objectContaining({ import_id: "i1", status: "open" }),
      }),
    );
    // Every row released: the empty state, and the heading count follows.
    mocks.quarantine.mockResolvedValue({
      data: { items: [], total: 0, limit: 25, offset: 0 },
      response: { status: 200 },
    });
    fireEvent.click(screen.getByRole("button", { name: "← Back to import report" }));
    expect(await screen.findByText("Why rows failed")).toBeInTheDocument();
  });

  it("the card shows how many rows are still waiting, and the download icon does not open it", async () => {
    mocks.report.mockResolvedValue({ data: { ...REPORT, quarantined: 26 }, response: { status: 200 } });
    mocks.changes.mockResolvedValue({ data: changesPage(1, 2), response: { status: 200 } });
    mocks.rowsCsv.mockResolvedValue({ data: new Blob(["a"]), response: { status: 200 } });
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    mocks.quarantine.mockResolvedValue({
      data: { items: [], total: 20, limit: 25, offset: 0 },
      response: { status: 200 },
    });
    render(<ImportReport importId="i1" />);

    const card = (await screen.findByText("Quarantined")).closest("[data-stat]");
    await waitFor(() => expect(card).toHaveTextContent("20"));
    fireEvent.click(screen.getByRole("button", { name: "Download Quarantined CSV" }));

    await waitFor(() => expect(mocks.rowsCsv).toHaveBeenCalledOnce());
    expect(screen.queryByText(/Quarantined from/)).not.toBeInTheDocument();
  });

  it("a card whose count is 0 is disabled: aria-disabled, No rows tooltip, no open button, disabled download", async () => {
    mocks.report.mockResolvedValue({
      data: { ...REPORT, quarantined: 0, rejected: 0, duplicates_found: 0, failure_reasons: [] },
      response: { status: 200 },
    });
    mocks.changes.mockResolvedValue({ data: { total: 0, page: 1, page_size: 50, items: [] }, response: { status: 200 } });
    render(<ImportReport importId="i1" />);

    expect(await screen.findByText("No row was rejected or quarantined.")).toBeInTheDocument();
    for (const label of ["Quarantined", "Rejected", "Possible duplicates"]) {
      const card = screen.getByText(label).closest("[data-stat]");
      expect(card).toHaveAttribute("aria-disabled", "true");
      expect(card).toHaveAttribute("title", "No rows");
    }
    // A disabled card has no open button and its download icon is disabled.
    expect(screen.queryByRole("button", { name: "Show the quarantined rows of this import" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Show the possible duplicates of this import" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Download Quarantined CSV" })).toBeDisabled();
    // Cards with rows stay live.
    expect(screen.getByText("New leads").closest("[data-stat]")).not.toHaveAttribute("aria-disabled");
    expect(screen.getByRole("button", { name: "Show the leads this import updated" })).toBeEnabled();
    // Cards without a list link to their CSV: live with rows, disabled at 0 (T-258).
    expect(screen.getByRole("button", { name: "Download the new rows as CSV" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Download the rejected rows as CSV" })).toBeDisabled();
  });

  it("Leads updated opens the existing changes list with the file name and count", async () => {
    mocks.report.mockResolvedValue({ data: REPORT, response: { status: 200 } });
    mocks.changes.mockResolvedValue({ data: changesPage(1, 2), response: { status: 200 } });
    render(<ImportReport importId="i1" />);

    fireEvent.click(await screen.findByRole("button", { name: "Show the leads this import updated" }));

    expect(await screen.findByText("Leads updated from leads.csv: 2")).toBeInTheDocument();
    expect(screen.getByLabelText("Changed leads")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "← Back to import report" }));
    expect(await screen.findByText("Why rows failed")).toBeInTheDocument();
  });

  it("Possible duplicates opens only this import's pairs and the card follows the open count", async () => {
    mocks.report.mockResolvedValue({ data: { ...REPORT, duplicates_found: 3 }, response: { status: 200 } });
    mocks.changes.mockResolvedValue({ data: changesPage(1, 2), response: { status: 200 } });
    mocks.duplicates.mockResolvedValue({
      data: { items: [], total: 2, limit: 25, offset: 0 },
      response: { status: 200 },
    });
    render(<ImportReport importId="i1" />);

    const card = (await screen.findByText("Possible duplicates")).closest("[data-stat]");
    await waitFor(() => expect(card).toHaveTextContent("2"));
    fireEvent.click(screen.getByRole("button", { name: "Show the possible duplicates of this import" }));

    expect(await screen.findByText("Possible duplicates from leads.csv: 2")).toBeInTheDocument();
    await waitFor(() =>
      expect(mocks.duplicates).toHaveBeenCalledWith({
        query: expect.objectContaining({ import_id: "i1", status: "all" }),
      }),
    );
  });
});

describe("ImportChangesList", () => {
  it("shows old and new values as plain text and pages with Next and Previous", async () => {
    mocks.changes.mockImplementation(({ query }: { query: { page: number } }) =>
      Promise.resolve({ data: changesPage(query.page, 51), response: { status: 200 } }),
    );
    const { container } = render(<ImportChangesList importId="i1" />);

    expect(await screen.findByText("Lead on page 1")).toBeInTheDocument();
    // Rows start collapsed (T-177): open the first lead to see its field changes.
    expect(screen.queryByText("Job title")).not.toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: /View changes/ })[0]);
    expect(screen.getByText("Job title")).toBeInTheDocument();
    expect(screen.getByText("(empty)")).toBeInTheDocument();
    expect(screen.getByText(/<b>CTO<\/b>/)).toBeInTheDocument();
    expect(container.querySelector("b")).toBeNull(); // uploaded text is never parsed as HTML
    expect(screen.getByText("Page 1 of 2 (51 leads)")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("Lead on page 2")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
    expect(mocks.changes.mock.calls.at(-1)?.[0]).toMatchObject({ query: { page: 2 } });
  });

  it("says so when no lead was changed", async () => {
    mocks.changes.mockResolvedValue({ data: { total: 0, page: 1, page_size: 50, items: [] }, response: { status: 200 } });
    render(<ImportChangesList importId="i1" />);

    expect(await screen.findByText("This import did not change any existing lead.")).toBeInTheDocument();
  });
});
