/**
 * Component tests for the Knowledge base screen (task M4-A5, D-088, D-113).
 *
 * Needed so listing, the status tabs and browser filters, creating, editing, approving and
 * retiring (with its confirm step), the embedding notes and the display of the server's
 * refusals cannot regress unnoticed. The generated API client and the signed-in user are
 * faked, so no request is sent; every row is synthetic. Permissions stay on the server: the
 * role only decides which layout is drawn.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import KnowledgeScreen from "@/components/content/KnowledgeScreen";

const mocks = vi.hoisted(() => ({
  role: "admin",
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  approve: vi.fn(),
  retire: vi.fn(),
  waiting: vi.fn(),
}));

vi.mock("@/lib/auth-context", () => ({ useCurrentUser: () => ({ role: mocks.role }) }));
vi.mock("@/lib/content/api", () => ({
  listKnowledgeItemsKnowledgeItemsGet: mocks.list,
  createKnowledgeItemKnowledgeItemsPost: mocks.create,
  updateKnowledgeItemKnowledgeItemsItemIdPatch: mocks.update,
  approveKnowledgeItemKnowledgeItemsItemIdApprovePost: mocks.approve,
  retireKnowledgeItemKnowledgeItemsItemIdRetirePost: mocks.retire,
}));

// T-610: the admin layout also loads the waiting proof-point count for the Review tab badge.
// The real labels and helpers stay (the screen also imports the source dialogs, which use them).
vi.mock("@/lib/content/knowledgeSources", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/content/knowledgeSources")>()),
  listKnowledgeCandidatesKnowledgeCandidatesGet: mocks.waiting,
}));

const base = {
  type: "solution",
  body: "We implement Salesforce for mid-sized teams.",
  size_tags: [],
  industry_tags: [],
  embedding_error_class: null,
  created_by: null,
  approved_by: null,
  approved_at: null,
  retired_at: null,
  created_at: "2026-11-29T10:00:00Z",
  updated_at: "2026-11-29T10:00:00Z",
};
const approved = { ...base, id: "k1", title: "Implementation", status: "approved", embedding_status: "embedded" };
const draft = { ...base, id: "k2", title: "Migration", status: "draft", embedding_status: null };
const failed = { ...base, id: "k3", title: "Health check", status: "approved", embedding_status: "failed", embedding_error_class: "AiUnavailableError" };

function listOf(items: unknown[]) {
  return { data: { items, total: items.length }, response: { status: 200 } };
}
function failure(status: number, error: unknown = {}) {
  return { error, response: { status } };
}

beforeEach(() => {
  vi.resetAllMocks();
  mocks.role = "admin";
  mocks.list.mockResolvedValue(listOf([approved, draft]));
  mocks.waiting.mockResolvedValue({ data: { items: [], total: 0 }, response: { status: 200 } });
});

/** Opens the "New knowledge item" dialog through the Add menu's first option (T-619). */
async function openNewItemDialog(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: /Add/ }));
  await user.click(screen.getByRole("menuitem", { name: "Write an item" }));
  return screen.getByRole("dialog", { name: "New knowledge item" });
}

describe("list, tabs and filters", () => {
  it("lists all items on start without a status filter", async () => {
    render(<KnowledgeScreen />);

    expect(await screen.findByText("Implementation")).toBeInTheDocument();
    expect(screen.getByText("Migration")).toBeInTheDocument();
    expect(mocks.list).toHaveBeenCalledWith({ query: { item_status: undefined } });
  });

  it("asks the server for one status when a tab is chosen", async () => {
    const user = userEvent.setup();
    render(<KnowledgeScreen />);
    await screen.findByText("Implementation");

    await user.click(screen.getByRole("radio", { name: "Draft" }));

    await waitFor(() =>
      expect(mocks.list).toHaveBeenLastCalledWith({ query: { item_status: "draft" } }),
    );
  });

  it("filters the loaded items by title in the browser without a new request", async () => {
    const user = userEvent.setup();
    render(<KnowledgeScreen />);
    await screen.findByText("Implementation");

    await user.type(screen.getByLabelText("Title contains"), "migr");

    expect(screen.queryByText("Implementation")).not.toBeInTheDocument();
    expect(screen.getByText("Migration")).toBeInTheDocument();
    expect(mocks.list).toHaveBeenCalledTimes(1);
  });

  it("shows the filter empty message when the filters match nothing", async () => {
    const user = userEvent.setup();
    render(<KnowledgeScreen />);
    await screen.findByText("Implementation");

    await user.type(screen.getByLabelText("Title contains"), "zzz");

    expect(await screen.findByText("No knowledge base items match these filters.")).toBeInTheDocument();
  });

  it("shows the server's refusal when the list cannot load", async () => {
    mocks.list.mockResolvedValue(failure(500));
    render(<KnowledgeScreen />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong");
  });
});

describe("embedding status", () => {
  it("explains a failed embedding and how to recover", async () => {
    mocks.list.mockResolvedValue(listOf([failed]));
    render(<KnowledgeScreen />);

    expect(await screen.findByText("Embedding failed (AiUnavailableError)")).toBeInTheDocument();
    expect(screen.getByText(/edited and approved again/)).toBeInTheDocument();
  });

  // The Refresh button was removed in 0263642; reloading after a write is covered by the admin
  // action tests below ("... and reloads the list").
});

describe("admin actions", () => {
  it("creates an item as a draft and reloads the list", async () => {
    const user = userEvent.setup();
    mocks.create.mockResolvedValue({ data: { ...draft, id: "k9" }, response: { status: 201 } });
    render(<KnowledgeScreen />);
    await screen.findByText("Implementation");

    await openNewItemDialog(user);
    await user.type(screen.getByLabelText("Title"), "Managed support");
    await user.type(screen.getByLabelText("Text"), "Ongoing support.");
    await user.click(screen.getByLabelText("SMB"));
    await user.click(screen.getByRole("button", { name: "Save as draft" }));

    await waitFor(() =>
      expect(mocks.create).toHaveBeenCalledWith({
        body: {
          type: "solution",
          title: "Managed support",
          body: "Ongoing support.",
          size_tags: ["smb"],
          industry_tags: [],
        },
      }),
    );
    expect(await screen.findByRole("status")).toHaveTextContent("Item saved as a draft");
    expect(mocks.list).toHaveBeenCalledTimes(2);
  });

  it("sends only the changed fields when editing and warns that an approved item returns to draft", async () => {
    const user = userEvent.setup();
    mocks.update.mockResolvedValue({ data: { ...approved, title: "Implementation v2" }, response: { status: 200 } });
    render(<KnowledgeScreen />);
    await screen.findByText("Implementation");

    await user.click(screen.getByRole("button", { name: "Edit Implementation" }));
    expect(screen.getByRole("note")).toHaveTextContent("returns this item to draft");
    const title = screen.getByLabelText("Title");
    await user.clear(title);
    await user.type(title, "Implementation v2");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() =>
      expect(mocks.update).toHaveBeenCalledWith({
        path: { item_id: "k1" },
        body: { title: "Implementation v2" },
      }),
    );
  });

  it("approves a draft", async () => {
    const user = userEvent.setup();
    mocks.approve.mockResolvedValue({ data: { ...draft, status: "approved" }, response: { status: 200 } });
    render(<KnowledgeScreen />);
    await screen.findByText("Migration");

    await user.click(screen.getByRole("button", { name: "Approve Migration" }));

    await waitFor(() => expect(mocks.approve).toHaveBeenCalledWith({ path: { item_id: "k2" } }));
    expect(await screen.findByRole("status")).toHaveTextContent("Item approved");
  });

  it("retires only after the second click and not when the admin keeps the item", async () => {
    const user = userEvent.setup();
    mocks.retire.mockResolvedValue({ data: { ...approved, status: "retired" }, response: { status: 200 } });
    render(<KnowledgeScreen />);
    await screen.findByText("Implementation");

    await user.click(screen.getByRole("button", { name: "Retire Implementation" }));
    expect(mocks.retire).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Keep item" }));
    expect(mocks.retire).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Retire Implementation" }));
    await user.click(screen.getByRole("button", { name: "Confirm retire" }));

    await waitFor(() => expect(mocks.retire).toHaveBeenCalledWith({ path: { item_id: "k1" } }));
  });

  it("shows the server's text for a 409 and reloads the list", async () => {
    const user = userEvent.setup();
    mocks.approve.mockResolvedValue(failure(409, { detail: "The item is not a draft." }));
    render(<KnowledgeScreen />);
    await screen.findByText("Migration");

    await user.click(screen.getByRole("button", { name: "Approve Migration" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("The item is not a draft.");
    await waitFor(() => expect(mocks.list).toHaveBeenCalledTimes(2));
  });

  it("shows a refusal for a 403 and keeps the form values", async () => {
    const user = userEvent.setup();
    mocks.create.mockResolvedValue(failure(403));
    render(<KnowledgeScreen />);
    await screen.findByText("Implementation");

    await openNewItemDialog(user);
    await user.type(screen.getByLabelText("Title"), "Kept");
    await user.click(screen.getByRole("button", { name: "Save as draft" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("only an admin");
    expect(screen.getByLabelText("Title")).toHaveValue("Kept");
  });
});

describe("read-only view", () => {
  it("shows the list without any action buttons or the New item button to a rep", async () => {
    mocks.role = "rep";
    render(<KnowledgeScreen />);

    expect(await screen.findByText("Implementation")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New item" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Add/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "Actions" })).not.toBeInTheDocument();
    const table = screen.getByRole("table");
    // The only buttons a rep gets are the read-only "Show text" toggles: no Edit, Approve or Retire.
    const names = within(table).queryAllByRole("button").map((button) => button.textContent ?? "");
    expect(names.every((name) => /Show text|Hide text/.test(name))).toBe(true);
  });
});
