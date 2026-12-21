/**
 * Component tests for the knowledge source screens (task T-610): Add menu, Review and Sources.
 *
 * Needed so the admin-only layout, the upload errors, the review decisions (single, bulk, edit,
 * reject, rescue) and the sources table (retry, retire, polling) cannot regress unnoticed. The
 * generated API calls and the signed-in user are faked, so no request is sent; every row is
 * synthetic. Permissions stay on the server: the role only decides which layout is drawn.
 */
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import KnowledgeScreen from "@/components/content/KnowledgeScreen";
import KnowledgeSourcesPanel from "@/components/content/KnowledgeSourcesPanel";
import { ToastProvider } from "@/components/ui/Toast";

const mocks = vi.hoisted(() => ({
  role: "admin",
  items: vi.fn(),
  listCandidates: vi.fn(),
  listSources: vi.fn(),
  listUsers: vi.fn(),
  upload: vi.fn(),
  addText: vi.fn(),
  approve: vi.fn(),
  reject: vi.fn(),
  rescue: vi.fn(),
  bulkApprove: vi.fn(),
  bulkReject: vi.fn(),
  retry: vi.fn(),
  retire: vi.fn(),
}));

vi.mock("@/lib/auth-context", () => ({ useCurrentUser: () => ({ role: mocks.role }) }));
vi.mock("@/lib/content/api", () => ({
  listKnowledgeItemsKnowledgeItemsGet: mocks.items,
  createKnowledgeItemKnowledgeItemsPost: vi.fn(),
  updateKnowledgeItemKnowledgeItemsItemIdPatch: vi.fn(),
  approveKnowledgeItemKnowledgeItemsItemIdApprovePost: vi.fn(),
  retireKnowledgeItemKnowledgeItemsItemIdRetirePost: vi.fn(),
}));
// Keep the real labels and helpers; replace only the generated calls.
vi.mock("@/lib/content/knowledgeSources", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/content/knowledgeSources")>()),
  listKnowledgeCandidatesKnowledgeCandidatesGet: mocks.listCandidates,
  listKnowledgeSourcesKnowledgeSourcesGet: mocks.listSources,
  listUsersUsersGet: mocks.listUsers,
  uploadKnowledgeDocumentKnowledgeSourcesUploadPost: mocks.upload,
  addKnowledgeTextKnowledgeSourcesTextPost: mocks.addText,
  approveKnowledgeCandidateKnowledgeCandidatesCandidateIdApprovePost: mocks.approve,
  rejectKnowledgeCandidateKnowledgeCandidatesCandidateIdRejectPost: mocks.reject,
  rescueKnowledgeCandidateKnowledgeCandidatesCandidateIdRescuePost: mocks.rescue,
  bulkApproveKnowledgeCandidatesKnowledgeCandidatesBulkApprovePost: mocks.bulkApprove,
  bulkRejectKnowledgeCandidatesKnowledgeCandidatesBulkRejectPost: mocks.bulkReject,
  retryKnowledgeSourceKnowledgeSourcesSourceIdRetryPost: mocks.retry,
  retireKnowledgeSourceKnowledgeSourcesSourceIdRetirePost: mocks.retire,
}));

function ok<T>(data: T) {
  return { data, response: { status: 200 } };
}
function failure(status: number, error: unknown = {}) {
  return { error, response: { status } };
}

const counts = { pending_review: 0, auto_rejected: 0, approved: 0, rejected: 0 };
function makeSource(over: Record<string, unknown> = {}) {
  return {
    id: "s1",
    source_type: "document",
    name: "Case studies.pdf",
    status: "ready",
    error_message: null,
    note: null,
    chunk_count: 6,
    size_bytes: 1000,
    counts: { ...counts, pending_review: 2 },
    created_by: "u1",
    created_at: "2026-12-01T10:00:00Z",
    updated_at: "2026-12-01T10:00:00Z",
    retired_at: null,
    ...over,
  };
}
function makeCandidate(id: string, text: string, over: Record<string, unknown> = {}) {
  return {
    id,
    source_id: "s1",
    source_name: "Case studies.pdf",
    chunk_id: `c-${id}`,
    text,
    verdict: "pending",
    auto_reason: null,
    auto_reason_label: null,
    review_state: "pending",
    knowledge_item_id: null,
    reviewed_at: null,
    created_at: "2026-12-01T10:00:00Z",
    source_text: `Source passage for ${id}.`,
    source_location: "Results, page 3",
    ...over,
  };
}
const PROOF_A = "Acme Test Co cut reporting time by 40%.";
const PROOF_B = "Acme Test Co migrated Orion Retail in 12 weeks.";

function renderScreen() {
  return render(
    <ToastProvider>
      <KnowledgeScreen />
    </ToastProvider>,
  );
}

beforeEach(() => {
  vi.resetAllMocks();
  mocks.role = "admin";
  mocks.items.mockResolvedValue(ok({ items: [], total: 0 }));
  mocks.listCandidates.mockResolvedValue(ok({ items: [], total: 0 }));
  mocks.listSources.mockResolvedValue(ok({ items: [makeSource()], total: 1 }));
  mocks.listUsers.mockResolvedValue(ok([{ id: "u1", name: "Asha Admin", email: "asha@example.test" }]));
});

afterEach(() => {
  vi.useRealTimers();
});

describe("layout and permissions", () => {
  it("shows an admin the Add menu and the three tabs", async () => {
    renderScreen();

    expect(await screen.findByRole("tab", { name: "Items" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Review" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Sources" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Add/ })).toBeInTheDocument();
  });

  it("shows a rep neither the Add menu nor the tabs and never loads candidates", async () => {
    mocks.role = "rep";
    renderScreen();

    await waitFor(() => expect(mocks.items).toHaveBeenCalled());
    expect(screen.queryByRole("tab", { name: "Review" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Sources" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Add/ })).not.toBeInTheDocument();
    expect(mocks.listCandidates).not.toHaveBeenCalled();
  });

  it("shows the number of waiting proof points as a badge on Review", async () => {
    mocks.listCandidates.mockResolvedValue(ok({ items: [], total: 7 }));
    renderScreen();

    expect(await screen.findByRole("tab", { name: "Review, 7 waiting" })).toBeInTheDocument();
  });

  it("offers Write an item, Upload document, Add text and Import from website, in that order", async () => {
    const user = userEvent.setup();
    renderScreen();

    await user.click(await screen.findByRole("button", { name: /Add/ }));

    expect(screen.getByRole("menuitem", { name: "Upload document" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "Add text" })).toBeInTheDocument();
    expect(screen.getAllByRole("menuitem").map((item) => item.getAttribute("aria-label"))).toEqual([
      "Write an item",
      "Upload document",
      "Add text",
      "Import from website",
    ]);
  });
});

describe("upload and add text", () => {
  async function openUpload() {
    const user = userEvent.setup();
    renderScreen();
    await user.click(await screen.findByRole("button", { name: /Add/ }));
    await user.click(screen.getByRole("menuitem", { name: "Upload document" }));
    return user;
  }
  const pdf = () => new File(["x"], "report.pdf", { type: "application/pdf" });

  it("shows the hint and refuses to upload without a file", async () => {
    const user = await openUpload();

    expect(screen.getByText("PDF, DOCX, TXT or MD, up to 10 MB", { selector: ".muted" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Upload" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Choose a PDF, DOCX, TXT or MD file first.");
    expect(mocks.upload).not.toHaveBeenCalled();
  });

  it("shows the scanned-PDF refusal as the server worded it", async () => {
    mocks.upload.mockResolvedValue(failure(422, { detail: "no text layer, OCR not supported" }));
    const user = await openUpload();

    await user.upload(screen.getByLabelText("Document file"), pdf());
    await user.click(screen.getByRole("button", { name: "Upload" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("no text layer, OCR not supported");
  });

  it("explains a file over the size limit (413)", async () => {
    mocks.upload.mockResolvedValue(failure(413, {}));
    const user = await openUpload();

    await user.upload(screen.getByLabelText("Document file"), pdf());
    await user.click(screen.getByRole("button", { name: "Upload" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("larger than the 10 MB limit");
  });

  it("says Already added for a duplicate and links to that source", async () => {
    mocks.upload.mockResolvedValue(
      ok({ already_existed: true, source: makeSource({ id: "s9", name: "Existing.pdf" }) }),
    );
    mocks.listSources.mockResolvedValue(
      ok({ items: [makeSource({ id: "s9", name: "Existing.pdf" })], total: 1 }),
    );
    const user = await openUpload();

    await user.upload(screen.getByLabelText("Document file"), pdf());
    await user.click(screen.getByRole("button", { name: "Upload" }));
    expect(await screen.findByText("Already added")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Show source" }));

    expect(await screen.findByRole("table", { name: "Knowledge sources" })).toBeInTheDocument();
    expect(screen.getByText("Existing.pdf")).toBeInTheDocument();
  });

  it("confirms a new document with a toast and opens the Sources tab", async () => {
    mocks.upload.mockResolvedValue(ok({ already_existed: false, source: makeSource({ name: "New.pdf" }) }));
    const user = await openUpload();

    await user.upload(screen.getByLabelText("Document file"), pdf());
    await user.click(screen.getByRole("button", { name: "Upload" }));

    expect(await screen.findByText(/"New.pdf" was added/)).toBeInTheDocument();
    expect(await screen.findByRole("table", { name: "Knowledge sources" })).toBeInTheDocument();
  });

  it("counts the characters of pasted text and sends name and text", async () => {
    mocks.addText.mockResolvedValue(ok({ already_existed: false, source: makeSource({ name: "Notes" }) }));
    const user = userEvent.setup();
    renderScreen();
    await user.click(await screen.findByRole("button", { name: /Add/ }));
    await user.click(screen.getByRole("menuitem", { name: "Add text" }));

    await user.type(screen.getByLabelText("Name"), "Notes");
    await user.type(screen.getByLabelText("Text"), "Hello");
    expect(screen.getByText("5 / 200,000 characters")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add text" }));

    await waitFor(() =>
      expect(mocks.addText).toHaveBeenCalledWith({ body: { name: "Notes", text: "Hello" } }),
    );
  });

  it("shows the server's message when pasted text is too long (413)", async () => {
    mocks.addText.mockResolvedValue(failure(413, { detail: "The text is longer than the limit." }));
    const user = userEvent.setup();
    renderScreen();
    await user.click(await screen.findByRole("button", { name: /Add/ }));
    await user.click(screen.getByRole("menuitem", { name: "Add text" }));

    await user.type(screen.getByLabelText("Name"), "Notes");
    await user.type(screen.getByLabelText("Text"), "Hello");
    await user.click(screen.getByRole("button", { name: "Add text" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("The text is longer than the limit.");
  });
});

describe("review tab", () => {
  async function openReview(candidates = [makeCandidate("k1", PROOF_A), makeCandidate("k2", PROOF_B)]) {
    mocks.listCandidates.mockResolvedValue(ok({ items: candidates, total: candidates.length }));
    const user = userEvent.setup();
    renderScreen();
    await user.click(await screen.findByRole("tab", { name: /Review/ }));
    await screen.findByText(candidates[0]?.text ?? "No proof points waiting.");
    return user;
  }

  it("lists proof points with source and location, and shows the excerpt on demand", async () => {
    const user = await openReview();

    expect(screen.getAllByText(/Case studies.pdf · Results, page 3/)).toHaveLength(2);
    expect(screen.queryByText("Source passage for k1.")).not.toBeInTheDocument();
    await user.click(screen.getAllByRole("button", { name: /Show source excerpt/ })[0]);

    expect(screen.getByText("Source passage for k1.")).toBeInTheDocument();
    expect(
      screen.getByText("Approve a proof point once; it is then available to the email writer. Rejected ones will not come back."),
    ).toBeInTheDocument();
  });

  it("shows the empty state when nothing is waiting", async () => {
    mocks.listCandidates.mockResolvedValue(ok({ items: [], total: 0 }));
    const user = userEvent.setup();
    renderScreen();
    await user.click(await screen.findByRole("tab", { name: /Review/ }));

    expect(await screen.findByText("No proof points waiting.")).toBeInTheDocument();
    expect(screen.getByText("Upload a document to get started.")).toBeInTheDocument();
  });

  it("shows an error state with Retry when the list cannot load", async () => {
    mocks.listCandidates.mockResolvedValue(failure(500));
    const user = userEvent.setup();
    renderScreen();
    await user.click(await screen.findByRole("tab", { name: /Review/ }));

    expect(await screen.findByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("approves one proof point, confirms with a toast and refreshes the Items tab data", async () => {
    mocks.approve.mockResolvedValue(ok(makeCandidate("k1", PROOF_A)));
    const user = await openReview();
    const itemCalls = mocks.items.mock.calls.length;

    await user.click(screen.getByRole("button", { name: `Approve: ${PROOF_A}` }));

    await waitFor(() =>
      expect(mocks.approve).toHaveBeenCalledWith({ path: { candidate_id: "k1" }, body: {} }),
    );
    expect(await screen.findByText(/Approved\. It will appear under Items/)).toBeInTheDocument();
    await waitFor(() => expect(mocks.items.mock.calls.length).toBeGreaterThan(itemCalls));
  });

  it("sends the edited text when approving after an edit", async () => {
    mocks.approve.mockResolvedValue(ok(makeCandidate("k1", "Edited.")));
    const user = await openReview();

    await user.click(screen.getByRole("button", { name: `Edit then approve: ${PROOF_A}` }));
    const dialog = screen.getByRole("dialog", { name: "Edit then approve" });
    const box = within(dialog).getByLabelText("Proof point");
    await user.clear(box);
    await user.type(box, "Acme Test Co cut reporting time by 40% in 2023.");
    await user.click(within(dialog).getByRole("button", { name: "Approve with this text" }));

    await waitFor(() =>
      expect(mocks.approve).toHaveBeenCalledWith({
        path: { candidate_id: "k1" },
        body: { text: "Acme Test Co cut reporting time by 40% in 2023." },
      }),
    );
  });

  it("keeps the edit dialog open and shows the refusal when the server rejects the text", async () => {
    mocks.approve.mockResolvedValue(failure(422, { detail: "Text is too short." }));
    const user = await openReview();

    await user.click(screen.getByRole("button", { name: `Edit then approve: ${PROOF_A}` }));
    const dialog = screen.getByRole("dialog", { name: "Edit then approve" });
    await user.click(within(dialog).getByRole("button", { name: "Approve with this text" }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Text is too short.");
  });

  it("rejects one proof point", async () => {
    mocks.reject.mockResolvedValue(ok(makeCandidate("k2", PROOF_B)));
    const user = await openReview();

    await user.click(screen.getByRole("button", { name: `Reject: ${PROOF_B}` }));

    await waitFor(() => expect(mocks.reject).toHaveBeenCalledWith({ path: { candidate_id: "k2" } }));
    expect(await screen.findByText(/Rejected\. It will not come back\./)).toBeInTheDocument();
  });

  it("refreshes the list and explains when the proof point was already decided (409)", async () => {
    mocks.approve.mockResolvedValue(failure(409, { detail: "This proof point was already decided." }));
    const user = await openReview();
    const calls = mocks.listCandidates.mock.calls.length;

    await user.click(screen.getByRole("button", { name: `Approve: ${PROOF_A}` }));

    expect(await screen.findByText("This proof point was already decided.")).toBeInTheDocument();
    await waitFor(() => expect(mocks.listCandidates.mock.calls.length).toBeGreaterThan(calls));
  });

  it("selects all on the page and bulk approves, reporting applied and skipped", async () => {
    mocks.bulkApprove.mockResolvedValue(ok({ succeeded: 1, skipped: 1, knowledge_item_ids: ["i1"] }));
    const user = await openReview();
    expect(screen.getByRole("button", { name: "Approve selected" })).toBeDisabled();

    await user.click(screen.getByRole("checkbox", { name: "Select all on this page" }));
    await user.click(screen.getByRole("button", { name: "Approve selected" }));

    await waitFor(() => expect(mocks.bulkApprove).toHaveBeenCalledWith({ body: { ids: ["k1", "k2"] } }));
    expect(await screen.findByText(/1 approved\. 1 was skipped/)).toBeInTheDocument();
  });

  it("bulk rejects only the ticked proof points", async () => {
    mocks.bulkReject.mockResolvedValue(ok({ succeeded: 1, skipped: 0, knowledge_item_ids: [] }));
    const user = await openReview();

    await user.click(screen.getByRole("checkbox", { name: `Select: ${PROOF_B}` }));
    await user.click(screen.getByRole("button", { name: "Reject selected" }));

    await waitFor(() => expect(mocks.bulkReject).toHaveBeenCalledWith({ body: { ids: ["k2"] } }));
    expect(await screen.findByText(/1 rejected\. 0 were skipped/)).toBeInTheDocument();
  });

  it("filters by source", async () => {
    const user = await openReview();

    await user.selectOptions(screen.getByLabelText("Source"), "s1");

    await waitFor(() =>
      expect(mocks.listCandidates).toHaveBeenLastCalledWith({
        query: expect.objectContaining({ source_id: "s1", verdict: "pending" }),
      }),
    );
  });

  it("lists auto-rejected proof points with their reason and rescues one", async () => {
    mocks.rescue.mockResolvedValue(ok(makeCandidate("h1", "Hidden fact.")));
    const user = await openReview();
    mocks.listCandidates.mockResolvedValue(
      ok({
        items: [
          makeCandidate("h1", "Acme Test Co serves 35 clients.", {
            verdict: "auto_rejected",
            auto_reason: "not_in_source",
            auto_reason_label: "Not in source",
          }),
        ],
        total: 1,
      }),
    );

    await user.click(screen.getByRole("checkbox", { name: "Show auto-rejected" }));

    expect(await screen.findByText("Not in source")).toBeInTheDocument();
    expect(mocks.listCandidates).toHaveBeenLastCalledWith({
      query: expect.objectContaining({ verdict: "auto_rejected" }),
    });
    expect(screen.queryByRole("button", { name: "Approve selected" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Rescue: Acme Test Co serves 35 clients." }));

    await waitFor(() => expect(mocks.rescue).toHaveBeenCalledWith({ path: { candidate_id: "h1" } }));
  });
});

describe("sources tab", () => {
  /**
   * Opens the Sources tab and waits for what the test expects: the table (default, when there are
   * sources), the empty state (no table is drawn for an empty list) or the error state (a failed
   * load draws no table either).
   */
  async function openSources(sources = [makeSource()], expected: "table" | "empty" | "error" = "table") {
    mocks.listSources.mockResolvedValue(ok({ items: sources, total: sources.length }));
    return openTab(expected);
  }
  async function openTab(expected: "table" | "empty" | "error") {
    const user = userEvent.setup();
    renderScreen();
    await user.click(await screen.findByRole("tab", { name: "Sources" }));
    await waitFor(() => expect(screen.getByRole("tab", { name: "Sources", selected: true })).toBeInTheDocument());
    if (expected === "table") {
      await screen.findByRole("table", { name: "Knowledge sources" });
    } else {
      await screen.findByText(expected === "empty" ? "No sources yet." : "Something went wrong");
      expect(screen.queryByRole("table", { name: "Knowledge sources" })).not.toBeInTheDocument();
    }
    return user;
  }

  it("lists name, type, status, chunks, waiting count, uploader and date", async () => {
    await openSources();

    const row = (await screen.findByText("Case studies.pdf")).closest("tr") as HTMLElement;
    expect(within(row).getByText("Document")).toBeInTheDocument();
    expect(within(row).getByText("Imported")).toBeInTheDocument();
    expect(within(row).getByText("6")).toBeInTheDocument();
    expect(within(row).getByText("2")).toBeInTheDocument();
    expect(await within(row).findByText("Asha Admin")).toBeInTheDocument();
  });

  it("shows the empty state when there are no sources", async () => {
    await openSources([], "empty");

    expect(screen.getByText("No sources yet.")).toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Knowledge sources" })).not.toBeInTheDocument();
  });

  it("shows an error state and no table when the list cannot load", async () => {
    mocks.listSources.mockResolvedValue(failure(500, {}));

    await openTab("error");

    // The ErrorState draws its title and the message; both start with the same words.
    expect(screen.getAllByText(/Something went wrong/)).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("shows a failed source's error and retries it", async () => {
    mocks.retry.mockResolvedValue(ok(makeSource({ status: "uploaded" })));
    const user = await openSources([
      makeSource({ status: "failed", error_message: "no text layer, OCR not supported" }),
    ]);

    expect(screen.getByText("no text layer, OCR not supported")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Retry Case studies.pdf" }));

    await waitFor(() => expect(mocks.retry).toHaveBeenCalledWith({ path: { source_id: "s1" } }));
  });

  it("retires a source after a confirm step, keeping approved items by default", async () => {
    mocks.retire.mockResolvedValue(
      ok({ source: makeSource({ retired_at: "2026-12-02T00:00:00Z" }), candidates_retired: 2, items_retired: 0 }),
    );
    const user = await openSources();

    await user.click(screen.getByRole("button", { name: "Retire Case studies.pdf" }));
    const dialog = screen.getByRole("alertdialog");
    expect(
      within(dialog).getByRole("checkbox", { name: "Also retire proof points already approved from this source" }),
    ).not.toBeChecked();
    await user.click(within(dialog).getByRole("button", { name: "Retire source" }));

    await waitFor(() =>
      expect(mocks.retire).toHaveBeenCalledWith({
        path: { source_id: "s1" },
        body: { retire_approved_items: false },
      }),
    );
    expect(await screen.findByText(/Source retired\. 2 undecided proof points released/)).toBeInTheDocument();
  });

  it("also retires approved items when the box is ticked", async () => {
    mocks.retire.mockResolvedValue(
      ok({ source: makeSource({ retired_at: "2026-12-02T00:00:00Z" }), candidates_retired: 0, items_retired: 3 }),
    );
    const user = await openSources();

    await user.click(screen.getByRole("button", { name: "Retire Case studies.pdf" }));
    const dialog = screen.getByRole("alertdialog");
    await user.click(
      within(dialog).getByRole("checkbox", { name: "Also retire proof points already approved from this source" }),
    );
    await user.click(within(dialog).getByRole("button", { name: "Retire source" }));

    await waitFor(() =>
      expect(mocks.retire).toHaveBeenCalledWith({
        path: { source_id: "s1" },
        body: { retire_approved_items: true },
      }),
    );
  });

  it("cancelling the confirm step retires nothing", async () => {
    const user = await openSources();

    await user.click(screen.getByRole("button", { name: "Retire Case studies.pdf" }));
    await user.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Cancel" }));

    expect(mocks.retire).not.toHaveBeenCalled();
  });
});

describe("polling", () => {
  it("reloads every few seconds while a source is extracting and stops when none is", async () => {
    vi.useFakeTimers();
    mocks.listSources
      .mockResolvedValueOnce(ok({ items: [makeSource({ status: "extracting" })], total: 1 }))
      .mockResolvedValueOnce(ok({ items: [makeSource({ status: "extracting" })], total: 1 }))
      .mockResolvedValue(ok({ items: [makeSource({ status: "ready" })], total: 1 }));
    const onChanged = vi.fn();
    render(
      <ToastProvider>
        <KnowledgeSourcesPanel refreshKey={0} highlightId={null} onChanged={onChanged} />
      </ToastProvider>,
    );
    await act(async () => {});
    expect(mocks.listSources).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });
    expect(mocks.listSources).toHaveBeenCalledTimes(2);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });
    expect(mocks.listSources).toHaveBeenCalledTimes(3);
    expect(screen.getByText("Imported")).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalledTimes(1); // the waiting count refreshes once processing ends

    await act(async () => {
      await vi.advanceTimersByTimeAsync(30000);
    });
    expect(mocks.listSources).toHaveBeenCalledTimes(3); // no more polling
  });

  it("does not poll when every source is already finished", async () => {
    vi.useFakeTimers();
    mocks.listSources.mockResolvedValue(ok({ items: [makeSource({ status: "failed" })], total: 1 }));
    render(
      <ToastProvider>
        <KnowledgeSourcesPanel refreshKey={0} highlightId={null} onChanged={vi.fn()} />
      </ToastProvider>,
    );
    await act(async () => {});

    await act(async () => {
      await vi.advanceTimersByTimeAsync(20000);
    });

    expect(mocks.listSources).toHaveBeenCalledTimes(1);
  });
});
