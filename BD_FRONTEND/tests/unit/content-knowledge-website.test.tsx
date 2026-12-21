/**
 * Component tests for the website import screens (task T-613).
 *
 * Needed so the "Import from website" dialog (validation, success, domain-not-allowed error,
 * duplicate), the website row of the Sources tab (type, address, counts, note), Re-sync with its
 * confirm step, the paged Pages view and the polling of a website in progress cannot regress
 * unnoticed, and so a rep is shown none of it. The generated API calls and the signed-in user are
 * faked, so no request is sent; every row is synthetic. Permissions stay on the server.
 */
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import KnowledgeScreen from "@/components/content/KnowledgeScreen";
import KnowledgeSourcesPanel from "@/components/content/KnowledgeSourcesPanel";
import { ToastProvider } from "@/components/ui/Toast";
import { describePageCounts, describeWebsiteFailure, looksLikeWebAddress } from "@/lib/content/knowledgeSources";

const mocks = vi.hoisted(() => ({
  role: "admin",
  items: vi.fn(),
  listCandidates: vi.fn(),
  listSources: vi.fn(),
  listUsers: vi.fn(),
  addWebsite: vi.fn(),
  resync: vi.fn(),
  listPages: vi.fn(),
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
  addKnowledgeWebsiteKnowledgeSourcesWebsitePost: mocks.addWebsite,
  resyncKnowledgeSourceKnowledgeSourcesSourceIdResyncPost: mocks.resync,
  listKnowledgeSourcePagesKnowledgeSourcesSourceIdPagesGet: mocks.listPages,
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
    id: "w1",
    source_type: "website",
    name: "alphaleo.tech",
    start_url: "https://alphaleo.tech/",
    status: "ready",
    error_message: null,
    note: null,
    chunk_count: 12,
    size_bytes: 0,
    counts: { ...counts, pending_review: 3 },
    page_counts: { ok: 23, skipped: 4, failed: 1, vanished: 2, waiting_analysis: 0 },
    created_by: "u1",
    created_at: "2026-12-01T10:00:00Z",
    updated_at: "2026-12-01T10:00:00Z",
    retired_at: null,
    ...over,
  };
}
function makePage(n: number, over: Record<string, unknown> = {}) {
  return {
    id: `p${n}`,
    url: `https://alphaleo.tech/page-${n}`,
    state: "ok",
    reason: null,
    http_status: 200,
    last_fetched_at: "2026-12-01T10:05:00Z",
    ...over,
  };
}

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
  mocks.listPages.mockResolvedValue(ok({ items: [], total: 0 }));
});

afterEach(() => {
  vi.useRealTimers();
});

describe("helpers", () => {
  it("accepts only http and https addresses", () => {
    expect(looksLikeWebAddress("https://alphaleo.tech/")).toBe(true);
    expect(looksLikeWebAddress("  http://alphaleo.tech ")).toBe(true);
    expect(looksLikeWebAddress("alphaleo.tech")).toBe(false);
    expect(looksLikeWebAddress("ftp://alphaleo.tech")).toBe(false);
    expect(looksLikeWebAddress("")).toBe(false);
  });

  it("describes page counts, and returns an empty list for none or unknown counts", () => {
    expect(describePageCounts(null)).toEqual([]);
    expect(describePageCounts(undefined)).toEqual([]);
    expect(describePageCounts({ ok: 0, skipped: 0, failed: 0, vanished: 0, waiting_analysis: 0 })).toEqual([]);
    expect(describePageCounts({ ok: 23, skipped: 4, failed: 1, vanished: 2, waiting_analysis: 0 })).toEqual([
      "23 fetched",
      "4 skipped",
      "1 failed",
      "2 vanished",
    ]);
  });

  it("words website failures, with the allowed-domains explanation for a refused domain", () => {
    expect(describeWebsiteFailure(undefined, {})).toMatch(/Cannot reach the server/);
    expect(describeWebsiteFailure(403, {})).toMatch(/only an admin/);
    expect(
      describeWebsiteFailure(422, { detail: "This website is not on the list of domains that can be imported." }),
    ).toMatch(/not on the list of domains.*Only allowed company domains/);
    expect(describeWebsiteFailure(422, { detail: "The website address is not valid." })).toBe(
      "The website address is not valid.",
    );
    expect(describeWebsiteFailure(500, {})).toBe("Something went wrong. Please try again.");
  });
});

describe("the Import from website dialog", () => {
  async function openDialog() {
    const user = userEvent.setup();
    renderScreen();
    await user.click(await screen.findByRole("button", { name: /Add/ }));
    await user.click(screen.getByRole("menuitem", { name: "Import from website" }));
    return user;
  }

  it("shows the helper text, the placeholder and an Import button that waits for a value", async () => {
    const user = await openDialog();

    expect(screen.getByText(/We read the public pages of your own website, politely, up to 100 pages/)).toBeInTheDocument();
    const field = screen.getByLabelText("Website address");
    expect(field).toHaveAttribute("placeholder", "https://alphaleo.tech/");
    expect(screen.getByRole("button", { name: "Import" })).toBeDisabled();
    await user.type(field, "x");
    expect(screen.getByRole("button", { name: "Import" })).toBeEnabled();
  });

  it("refuses an address that does not start with http:// or https:// without calling the server", async () => {
    const user = await openDialog();

    await user.type(screen.getByLabelText("Website address"), "alphaleo.tech");
    await user.click(screen.getByRole("button", { name: "Import" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("must start with http:// or https://");
    expect(mocks.addWebsite).not.toHaveBeenCalled();
  });

  it("starts the import, confirms with a toast, closes and opens the Sources tab", async () => {
    mocks.addWebsite.mockResolvedValue(ok({ already_existed: false, source: makeSource() }));
    const user = await openDialog();

    await user.type(screen.getByLabelText("Website address"), "https://alphaleo.tech/");
    await user.click(screen.getByRole("button", { name: "Import" }));

    await waitFor(() =>
      expect(mocks.addWebsite).toHaveBeenCalledWith({ body: { url: "https://alphaleo.tech/" } }),
    );
    expect(await screen.findByText("Website import started")).toBeInTheDocument();
    expect(await screen.findByRole("table", { name: "Knowledge sources" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Import from website" })).not.toBeInTheDocument();
  });

  it("explains a domain that is not allowed, using the server's sentence", async () => {
    mocks.addWebsite.mockResolvedValue(
      failure(422, { detail: "This website is not on the list of domains that can be imported." }),
    );
    const user = await openDialog();

    await user.type(screen.getByLabelText("Website address"), "https://example.com/");
    await user.click(screen.getByRole("button", { name: "Import" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("not on the list of domains that can be imported.");
    expect(alert).toHaveTextContent("Only allowed company domains can be imported");
  });

  it("shows the server's message for an invalid address", async () => {
    mocks.addWebsite.mockResolvedValue(failure(422, { detail: "The website address is not valid." }));
    const user = await openDialog();

    // Passes the dialog's own http(s) check, so the request is sent and the server refuses it.
    await user.type(screen.getByLabelText("Website address"), "https://alphaleo.tech:99999/");
    await user.click(screen.getByRole("button", { name: "Import" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("The website address is not valid.");
    expect(mocks.addWebsite).toHaveBeenCalledTimes(1);
  });

  it("shows a generic message for any other failure", async () => {
    mocks.addWebsite.mockResolvedValue(failure(500, {}));
    const user = await openDialog();

    await user.type(screen.getByLabelText("Website address"), "https://alphaleo.tech/");
    await user.click(screen.getByRole("button", { name: "Import" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong. Please try again.");
  });

  it("says Already added for a duplicate and shows that source on the Sources tab", async () => {
    mocks.addWebsite.mockResolvedValue(ok({ already_existed: true, source: makeSource() }));
    const user = await openDialog();

    await user.type(screen.getByLabelText("Website address"), "https://alphaleo.tech/");
    await user.click(screen.getByRole("button", { name: "Import" }));
    expect(await screen.findByText("Already added")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Show source" }));

    expect(await screen.findByRole("table", { name: "Knowledge sources" })).toBeInTheDocument();
    expect(screen.getByText("alphaleo.tech")).toBeInTheDocument();
  });
});

describe("a website row on the Sources tab", () => {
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

  it("shows the type, the start address, the page counts and the source note", async () => {
    await openSources([makeSource({ note: "Stopped at the limit of 100 pages; 12 more were found but not read." })]);

    const row = (await screen.findByText("alphaleo.tech")).closest("tr") as HTMLElement;
    expect(within(row).getByText("Website")).toBeInTheDocument();
    expect(within(row).getByText("https://alphaleo.tech/")).toBeInTheDocument();
    for (const part of ["23 fetched", "4 skipped", "1 failed", "2 vanished"]) {
      expect(within(row).getByText(part)).toBeInTheDocument();
    }
    expect(within(row).getByText(/Stopped at the limit of 100 pages/)).toBeInTheDocument();
    expect(within(row).getByRole("button", { name: "Re-sync alphaleo.tech" })).toBeInTheDocument();
    expect(within(row).getByRole("button", { name: "Pages of alphaleo.tech" })).toBeInTheDocument();
  });

  it("shows the progress text while a website is being read, and hides Re-sync", async () => {
    await openSources([
      makeSource({
        status: "extracting",
        note: "Fetched 23 of up to 100 pages.",
        page_counts: { ok: 23, skipped: 0, failed: 0, vanished: 0, waiting_analysis: 23 },
      }),
    ]);

    const row = (await screen.findByText("alphaleo.tech")).closest("tr") as HTMLElement;
    expect(within(row).getByText("Fetched 23 of up to 100 pages.")).toBeInTheDocument();
    expect(within(row).queryByRole("button", { name: /Re-sync/ })).not.toBeInTheDocument();
    expect(within(row).getByRole("button", { name: "Retire alphaleo.tech" })).toBeInTheDocument();
  });

  it("shows no counts line for a website with no pages yet, and no Re-sync or Pages on a document", async () => {
    await openSources([
      makeSource({ page_counts: { ok: 0, skipped: 0, failed: 0, vanished: 0, waiting_analysis: 0 } }),
      makeSource({ id: "d1", source_type: "document", name: "Case studies.pdf", start_url: null, page_counts: null }),
    ]);

    const website = (await screen.findByText("alphaleo.tech")).closest("tr") as HTMLElement;
    expect(within(website).queryByText(/fetched/)).not.toBeInTheDocument();
    const doc = screen.getByText("Case studies.pdf").closest("tr") as HTMLElement;
    expect(within(doc).getByText("Document")).toBeInTheDocument();
    expect(within(doc).queryByRole("button", { name: /Re-sync|Pages of/ })).not.toBeInTheDocument();
  });

  it("re-syncs only after the confirm step and tells the admin it started", async () => {
    mocks.resync.mockResolvedValue(ok(makeSource({ status: "uploaded" })));
    const user = await openSources();

    await user.click(await screen.findByRole("button", { name: "Re-sync alphaleo.tech" }));
    expect(
      screen.getByText("Only new or changed pages are read again. Pages that disappeared are flagged, not removed."),
    ).toBeInTheDocument();
    expect(mocks.resync).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Re-sync" }));

    await waitFor(() => expect(mocks.resync).toHaveBeenCalledWith({ path: { source_id: "w1" } }));
    expect(await screen.findByText(/Re-sync started/)).toBeInTheDocument();
  });

  it("cancelling the re-sync confirm step sends nothing", async () => {
    const user = await openSources();

    await user.click(await screen.findByRole("button", { name: "Re-sync alphaleo.tech" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    expect(mocks.resync).not.toHaveBeenCalled();
  });

  it("shows the server's refusal when a re-sync is not allowed (409)", async () => {
    mocks.resync.mockResolvedValue(failure(409, { detail: "This item is busy." }));
    const user = await openSources();

    await user.click(await screen.findByRole("button", { name: "Re-sync alphaleo.tech" }));
    await user.click(screen.getByRole("button", { name: "Re-sync" }));

    expect(await screen.findByText("This item is busy.")).toBeInTheDocument();
  });
});

describe("the Pages view", () => {
  async function openPages() {
    const user = userEvent.setup();
    renderScreen();
    await user.click(await screen.findByRole("tab", { name: "Sources" }));
    await user.click(await screen.findByRole("button", { name: "Pages of alphaleo.tech" }));
    return user;
  }

  it("lists the URL (full address in the title), state, reason and last fetched", async () => {
    const long = `https://alphaleo.tech/${"very-long-path/".repeat(12)}end`;
    mocks.listPages.mockResolvedValue(
      ok({
        items: [
          makePage(1, { url: long }),
          makePage(2, { state: "skipped", reason: "Blocked by robots.txt." }),
          makePage(3, { state: "vanished", reason: "Not found by the latest crawl.", last_fetched_at: null }),
          makePage(4, { state: "failed", reason: "The website did not answer in time." }),
        ],
        total: 4,
      }),
    );

    await openPages();

    const table = await screen.findByRole("table", { name: "Website pages" });
    expect(within(table).getByTitle(long)).toBeInTheDocument();
    expect(within(table).getByText("Skipped")).toBeInTheDocument();
    expect(within(table).getByText("Blocked by robots.txt.")).toBeInTheDocument();
    expect(within(table).getByText("Vanished")).toBeInTheDocument();
    expect(within(table).getByText("Failed")).toBeInTheDocument();
    expect(within(table).getByText("The website did not answer in time.")).toBeInTheDocument();
    expect(mocks.listPages).toHaveBeenCalledWith({
      path: { source_id: "w1" },
      query: { limit: 25, offset: 0 },
    });
  });

  it("pages through the list 25 at a time", async () => {
    mocks.listPages.mockImplementation(async ({ query }: { query: { offset: number } }) =>
      ok({
        items: [makePage(query.offset === 0 ? 1 : 26)],
        total: 30,
      }),
    );
    const user = await openPages();
    await screen.findByRole("table", { name: "Website pages" });
    expect(screen.getByText(/Showing 1–25 of 30 pages/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Next" }));

    await waitFor(() =>
      expect(mocks.listPages).toHaveBeenLastCalledWith({
        path: { source_id: "w1" },
        query: { limit: 25, offset: 25 },
      }),
    );
    expect(await screen.findByText("https://alphaleo.tech/page-26")).toBeInTheDocument();
  });

  it("shows an empty state with no table when there are no pages", async () => {
    await openPages();

    expect(await screen.findByText("No pages yet.")).toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Website pages" })).not.toBeInTheDocument();
  });

  it("shows an error state with Retry when the list cannot load", async () => {
    mocks.listPages.mockResolvedValueOnce(failure(500, {})).mockResolvedValue(ok({ items: [makePage(1)], total: 1 }));
    const user = await openPages();

    // The ErrorState shows its title ("Something went wrong") and the message under it, so the
    // words appear twice by design; check the alert as a whole and the empty state is gone.
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong");
    expect(alert).toHaveTextContent("Something went wrong. Please try again.");
    expect(screen.queryByText("No pages yet.")).not.toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Website pages" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByText("https://alphaleo.tech/page-1")).toBeInTheDocument();
  });
});

describe("polling a website", () => {
  function renderPanel() {
    return render(
      <ToastProvider>
        <KnowledgeSourcesPanel refreshKey={0} highlightId={null} onChanged={vi.fn()} />
      </ToastProvider>,
    );
  }

  it("keeps reloading the progress while a website is in progress, then stops", async () => {
    vi.useFakeTimers();
    const crawling = (fetched: number) =>
      ok({
        items: [
          makeSource({
            status: "extracting",
            note: `Fetched ${fetched} of up to 100 pages.`,
            page_counts: { ok: fetched, skipped: 0, failed: 0, vanished: 0, waiting_analysis: fetched },
          }),
        ],
        total: 1,
      });
    mocks.listSources
      .mockResolvedValueOnce(crawling(5))
      .mockResolvedValueOnce(crawling(10))
      .mockResolvedValue(ok({ items: [makeSource()], total: 1 }));
    renderPanel();
    await act(async () => {});
    expect(screen.getByText("Fetched 5 of up to 100 pages.")).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });
    expect(screen.getByText("Fetched 10 of up to 100 pages.")).toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });
    expect(screen.getByText("Imported")).toBeInTheDocument();
    expect(mocks.listSources).toHaveBeenCalledTimes(3);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(30000);
    });
    expect(mocks.listSources).toHaveBeenCalledTimes(3); // no more polling
  });
});

describe("a rep", () => {
  it("sees no Add menu, no Sources tab and never loads sources or pages", async () => {
    mocks.role = "rep";
    renderScreen();

    await waitFor(() => expect(mocks.items).toHaveBeenCalled());
    expect(screen.queryByRole("button", { name: /^Add/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Import from website" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Sources" })).not.toBeInTheDocument();
    expect(mocks.listSources).not.toHaveBeenCalled();
    expect(mocks.listPages).not.toHaveBeenCalled();
    expect(mocks.addWebsite).not.toHaveBeenCalled();
  });
});
