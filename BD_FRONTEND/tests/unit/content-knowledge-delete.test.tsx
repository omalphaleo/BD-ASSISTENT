/**
 * Component tests for the "Imported" feedback and the permanent delete of a source (task T-616).
 *
 * Needed so the finished status keeps reading "Imported", the "Imported <name>" toast appears once
 * per source (never again on later polls), and the Delete button, its confirm step, the optional
 * "also delete approved proof points" box, the success counts, the 409 refusal and the rep's
 * empty view cannot regress unnoticed. The generated API calls and the signed-in user are faked,
 * so no request is sent; every row is synthetic. The server owns every rule.
 */
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import KnowledgeScreen from "@/components/content/KnowledgeScreen";
import KnowledgeSourcesPanel from "@/components/content/KnowledgeSourcesPanel";
import { ToastProvider } from "@/components/ui/Toast";
import { describeDeleted, describeImported } from "@/lib/content/knowledgeSources";

const mocks = vi.hoisted(() => ({
  role: "admin",
  items: vi.fn(),
  listCandidates: vi.fn(),
  listSources: vi.fn(),
  listUsers: vi.fn(),
  del: vi.fn(),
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
  deleteKnowledgeSourceKnowledgeSourcesSourceIdDelete: mocks.del,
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
const DELETED = {
  chunks_deleted: 6,
  candidates_deleted: 3,
  pages_deleted: 0,
  items_deleted: 0,
  items_retired: 0,
};

function renderScreen() {
  return render(
    <ToastProvider>
      <KnowledgeScreen />
    </ToastProvider>,
  );
}
function renderPanel() {
  return render(
    <ToastProvider>
      <KnowledgeSourcesPanel refreshKey={0} highlightId={null} onChanged={vi.fn()} />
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

describe("the Imported wording", () => {
  it("words the toast for none, one and several proof points", () => {
    expect(describeImported("Site", 0)).toBe("Imported Site: no proof points found");
    expect(describeImported("Site", 1)).toBe("Imported Site: 1 proof point ready to review");
    expect(describeImported("Site", 4)).toBe("Imported Site: 4 proof points ready to review");
  });

  it("shows the finished status as Imported and keeps the other labels", async () => {
    mocks.listSources.mockResolvedValue(
      ok({
        items: [
          makeSource(),
          makeSource({ id: "s2", name: "B.pdf", status: "failed", error_message: "no text layer" }),
          makeSource({ id: "s3", name: "C.pdf", status: "extracting" }),
        ],
        total: 3,
      }),
    );
    const user = userEvent.setup();
    renderScreen();
    await user.click(await screen.findByRole("tab", { name: "Sources" }));
    await screen.findByRole("table", { name: "Knowledge sources" });

    expect(screen.getByText("Imported")).toBeInTheDocument();
    expect(screen.queryByText("Ready")).not.toBeInTheDocument();
    expect(screen.getByText("Failed")).toBeInTheDocument();
    expect(screen.getByText("Extracting")).toBeInTheDocument();
  });

  it("announces a finished source once, not on every poll, and not on the first load", async () => {
    vi.useFakeTimers();
    mocks.listSources
      .mockResolvedValueOnce(ok({ items: [makeSource({ status: "extracting", counts })], total: 1 }))
      .mockResolvedValue(ok({ items: [makeSource({ counts: { ...counts, pending_review: 5 } })], total: 1 }));
    renderPanel();
    await act(async () => {});
    expect(screen.queryByText(/^Imported Case studies/)).not.toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });
    expect(screen.getAllByText("Imported Case studies.pdf: 5 proof points ready to review")).toHaveLength(1);

    // Later reloads of the same finished source say nothing more: the toast closes by itself after
    // 6 seconds (Toast AUTO_DISMISS_MS) and no new one appears during the next 30 seconds of polling.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30000);
    });
    expect(screen.queryAllByText(/^Imported Case studies\.pdf:/)).toHaveLength(0);
  });

  it("says no proof points were found when none are waiting", async () => {
    vi.useFakeTimers();
    mocks.listSources
      .mockResolvedValueOnce(ok({ items: [makeSource({ status: "chunked", counts })], total: 1 }))
      .mockResolvedValue(ok({ items: [makeSource({ counts })], total: 1 }));
    renderPanel();
    await act(async () => {});

    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });

    expect(screen.getByText("Imported Case studies.pdf: no proof points found")).toBeInTheDocument();
  });

  it("does not announce a source that was already finished when the page opened", async () => {
    renderPanel();
    await screen.findByText("Case studies.pdf");

    expect(screen.queryByText(/^Imported Case studies\.pdf:/)).not.toBeInTheDocument();
  });
});

describe("deleting a source", () => {
  async function openSources(sources = [makeSource()]) {
    mocks.listSources.mockResolvedValue(ok({ items: sources, total: sources.length }));
    const user = userEvent.setup();
    renderScreen();
    await user.click(await screen.findByRole("tab", { name: "Sources" }));
    await screen.findByRole("table", { name: "Knowledge sources" });
    return user;
  }

  it("words the delete toast with the counts, including retired items", () => {
    expect(describeDeleted("Site", DELETED)).toBe("Deleted Site: 6 text parts, 3 proof points.");
    expect(
      describeDeleted("Site", { ...DELETED, pages_deleted: 1, items_deleted: 2, items_retired: 1 }),
    ).toBe(
      "Deleted Site: 6 text parts, 3 proof points, 1 page, 2 approved items deleted, 1 approved item retired because a campaign draft uses it.",
    );
  });

  it("shows Delete next to Retire and asks for confirmation with the warning text", async () => {
    const user = await openSources();

    await user.click(await screen.findByRole("button", { name: "Delete Case studies.pdf" }));

    expect(screen.getByText("Delete Case studies.pdf permanently?")).toBeInTheDocument();
    expect(
      screen.getByText(/This removes the source, its extracted text and its proof points from the database/),
    ).toBeInTheDocument();
    expect(screen.getByText(/This cannot be undone/)).toBeInTheDocument();
    expect(screen.getByLabelText("Also delete approved proof points from this source")).not.toBeChecked();
    expect(
      screen.getByText("Approved proof points already used in a campaign draft are retired instead of deleted."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retire Case studies.pdf" })).toBeInTheDocument();
    expect(mocks.del).not.toHaveBeenCalled();
  });

  it("sends delete_approved_items=false by default, toasts the counts and reloads the list", async () => {
    mocks.del.mockResolvedValue(ok(DELETED));
    const user = await openSources();
    mocks.listSources.mockResolvedValue(ok({ items: [], total: 0 }));

    await user.click(await screen.findByRole("button", { name: "Delete Case studies.pdf" }));
    await user.click(screen.getByRole("button", { name: "Delete source" }));

    await waitFor(() =>
      expect(mocks.del).toHaveBeenCalledWith({
        path: { source_id: "s1" },
        query: { delete_approved_items: false },
      }),
    );
    expect(await screen.findByText("Deleted Case studies.pdf: 6 text parts, 3 proof points.")).toBeInTheDocument();
    expect(await screen.findByText("No sources yet.")).toBeInTheDocument();
  });

  it("sends delete_approved_items=true when the box is ticked", async () => {
    mocks.del.mockResolvedValue(ok({ ...DELETED, items_deleted: 2, items_retired: 1 }));
    const user = await openSources();

    await user.click(await screen.findByRole("button", { name: "Delete Case studies.pdf" }));
    await user.click(screen.getByLabelText("Also delete approved proof points from this source"));
    await user.click(screen.getByRole("button", { name: "Delete source" }));

    await waitFor(() =>
      expect(mocks.del).toHaveBeenCalledWith({
        path: { source_id: "s1" },
        query: { delete_approved_items: true },
      }),
    );
    expect(await screen.findByText(/2 approved items deleted, 1 approved item retired/)).toBeInTheDocument();
  });

  it("shows the server's message when the source is still being processed (409)", async () => {
    mocks.del.mockResolvedValue(
      failure(409, { detail: "This source is still being processed. Wait until it has finished, then delete it." }),
    );
    const user = await openSources([makeSource({ status: "extracting" })]);

    await user.click(await screen.findByRole("button", { name: "Delete Case studies.pdf" }));
    await user.click(screen.getByRole("button", { name: "Delete source" }));

    expect(await screen.findByText(/still being processed\. Wait until it has finished/)).toBeInTheDocument();
    expect(screen.getByText("Case studies.pdf")).toBeInTheDocument();
  });

  it("cancelling the confirm step deletes nothing", async () => {
    const user = await openSources();

    await user.click(await screen.findByRole("button", { name: "Delete Case studies.pdf" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    expect(mocks.del).not.toHaveBeenCalled();
    expect(screen.queryByText("Delete Case studies.pdf permanently?")).not.toBeInTheDocument();
  });

  it("offers Delete on a retired source, which has no other action", async () => {
    await openSources([makeSource({ retired_at: "2026-12-02T10:00:00Z" })]);

    const row = (await screen.findByText("Case studies.pdf")).closest("tr") as HTMLElement;
    expect(within(row).getByRole("button", { name: "Delete Case studies.pdf" })).toBeInTheDocument();
    expect(within(row).queryByRole("button", { name: /Retire/ })).not.toBeInTheDocument();
  });

  it("shows a rep no Sources tab and no Delete button", async () => {
    mocks.role = "rep";
    renderScreen();

    await waitFor(() => expect(mocks.items).toHaveBeenCalled());
    expect(screen.queryByRole("tab", { name: "Sources" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Delete/ })).not.toBeInTheDocument();
    expect(mocks.listSources).not.toHaveBeenCalled();
    expect(mocks.del).not.toHaveBeenCalled();
  });
});
