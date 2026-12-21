/**
 * Component tests for the Knowledge base page layout (task T-619, admin view).
 *
 * Needed so the item form keeps opening in a dialog (never inline above the table), the Add menu
 * keeps its four options in order with keyboard support, the three empty states say the right
 * thing, the "waiting for review" banner and the Review badge appear only when proof points are
 * waiting, and a rep never sees any admin element. The generated API calls and the signed-in user
 * are faked, so no request is sent; every row is synthetic.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import KnowledgeScreen from "@/components/content/KnowledgeScreen";
import { ToastProvider } from "@/components/ui/Toast";

const mocks = vi.hoisted(() => ({
  role: "admin",
  items: vi.fn(),
  listCandidates: vi.fn(),
  listSources: vi.fn(),
  listUsers: vi.fn(),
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
}));

function ok<T>(data: T) {
  return { data, response: { status: 200 } };
}

const item = {
  id: "k1",
  type: "solution",
  title: "Implementation",
  body: "We implement Salesforce.",
  status: "approved",
  size_tags: [],
  industry_tags: [],
  embedding_status: "embedded",
  embedding_error_class: null,
  created_by: null,
  approved_by: null,
  approved_at: null,
  retired_at: null,
  created_at: "2026-11-29T10:00:00Z",
  updated_at: "2026-11-29T10:00:00Z",
};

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
  mocks.items.mockResolvedValue(ok({ items: [item], total: 1 }));
  mocks.listCandidates.mockResolvedValue(ok({ items: [], total: 0 }));
  mocks.listSources.mockResolvedValue(ok({ items: [], total: 0 }));
  mocks.listUsers.mockResolvedValue(ok([]));
});

describe("the item form opens in a dialog", () => {
  it("opens a dialog from Add > Write an item, not inline, and the table stays", async () => {
    const user = userEvent.setup();
    renderScreen();
    await screen.findByText("Implementation");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Add/ }));
    await user.click(screen.getByRole("menuitem", { name: "Write an item" }));

    const dialog = screen.getByRole("dialog", { name: "New knowledge item" });
    const form = within(dialog).getByRole("form", { name: "New knowledge item" });
    // The form is inside the dialog, never in the page next to the filters.
    expect(dialog).toContainElement(form);
    expect(screen.getByRole("form", { name: "Filter items" })).not.toContainElement(form);
    expect(screen.getByRole("table", { name: "Knowledge items" })).toBeInTheDocument();
    // Save and Cancel are in the dialog footer, outside the scrolling form body.
    expect(within(dialog).getByRole("button", { name: "Save as draft" })).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeInTheDocument();
    expect(within(form).queryByRole("button", { name: "Save as draft" })).not.toBeInTheDocument();
  });

  it("closes with Cancel and has no separate New item button", async () => {
    const user = userEvent.setup();
    renderScreen();
    await screen.findByText("Implementation");
    expect(screen.queryByRole("button", { name: "New item" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Add/ }));
    await user.click(screen.getByRole("menuitem", { name: "Write an item" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("opens the edit dialog from a row and has one Type filter on the page", async () => {
    const user = userEvent.setup();
    renderScreen();
    await screen.findByText("Implementation");

    expect(screen.getAllByLabelText("Type")).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Edit Implementation" }));

    expect(screen.getByRole("dialog", { name: "Edit knowledge item" })).toBeInTheDocument();
    // Editing never offers a Type field: the page still has only its one filter.
    expect(screen.getAllByLabelText("Type")).toHaveLength(1);
  });
});

describe("the Add menu", () => {
  it("has four options in order, each with a one-line hint", async () => {
    const user = userEvent.setup();
    renderScreen();
    await user.click(await screen.findByRole("button", { name: /Add/ }));

    const options = screen.getAllByRole("menuitem");
    expect(options.map((option) => option.getAttribute("aria-label"))).toEqual([
      "Write an item",
      "Upload document",
      "Add text",
      "Import from website",
    ]);
    expect(options.map((option) => option.textContent)).toEqual([
      "Write an itemWrite a single fact",
      "Upload documentPDF, DOCX, TXT or MD",
      "Add textPaste text",
      "Import from websiteRead your public website",
    ]);
  });

  it("moves with the arrow keys and closes with Escape, returning focus to the button", async () => {
    const user = userEvent.setup();
    renderScreen();
    const button = await screen.findByRole("button", { name: /Add/ });

    await user.click(button);
    expect(screen.getByRole("menuitem", { name: "Write an item" })).toHaveFocus();
    await user.keyboard("{ArrowDown}");
    expect(screen.getByRole("menuitem", { name: "Upload document" })).toHaveFocus();
    await user.keyboard("{ArrowUp}{ArrowUp}");
    expect(screen.getByRole("menuitem", { name: "Import from website" })).toHaveFocus();
    await user.keyboard("{Escape}");

    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(button).toHaveFocus();
    expect(button).toHaveAttribute("aria-expanded", "false");
  });
});

describe("empty states", () => {
  it("(a) admin, no items and nothing waiting: says so and points to Add", async () => {
    mocks.items.mockResolvedValue(ok({ items: [], total: 0 }));
    renderScreen();

    expect(await screen.findByText("No approved items yet.")).toBeInTheDocument();
    expect(screen.getByText("Use Add to upload a document or import your website.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Go to Review" })).not.toBeInTheDocument();
    expect(screen.queryByText("No knowledge base items match these filters.")).not.toBeInTheDocument();
  });

  it("(a) admin, no items and proof points waiting: offers Go to Review", async () => {
    const user = userEvent.setup();
    mocks.items.mockResolvedValue(ok({ items: [], total: 0 }));
    mocks.listCandidates.mockResolvedValue(ok({ items: [], total: 3 }));
    renderScreen();

    expect(await screen.findByText("3 proof points are waiting for your review.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Go to Review" }));

    expect(screen.getByRole("tab", { name: "Review, 3 waiting" })).toHaveAttribute("aria-selected", "true");
  });

  it("(b) filters matched nothing: keeps the filter message", async () => {
    const user = userEvent.setup();
    renderScreen();
    await screen.findByText("Implementation");

    await user.type(screen.getByLabelText("Title contains"), "zzz");

    expect(await screen.findByText("No knowledge base items match these filters.")).toBeInTheDocument();
    expect(screen.queryByText("No approved items yet.")).not.toBeInTheDocument();
  });

  it("(rep) no items: a plain message with no admin hint or button", async () => {
    mocks.role = "rep";
    mocks.items.mockResolvedValue(ok({ items: [], total: 0 }));
    renderScreen();

    expect(await screen.findByText("No knowledge base items yet.")).toBeInTheDocument();
    expect(screen.queryByText(/Use Add/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Go to Review" })).not.toBeInTheDocument();
  });
});

describe("the waiting banner and the Review badge", () => {
  it("shows the banner on Items and Sources, and Review now opens the Review tab", async () => {
    const user = userEvent.setup();
    mocks.listCandidates.mockResolvedValue(ok({ items: [], total: 5 }));
    renderScreen();

    expect(await screen.findByText("5 proof points are waiting for review.")).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "Sources" }));
    expect(screen.getByText("5 proof points are waiting for review.")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Review now" }));

    expect(screen.getByRole("tab", { name: "Review, 5 waiting" })).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByText("5 proof points are waiting for review.")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Review now" })).not.toBeInTheDocument();
  });

  it("hides the banner and the badge when nothing is waiting", async () => {
    renderScreen();
    await screen.findByText("Implementation");

    await waitFor(() => expect(mocks.listCandidates).toHaveBeenCalled());
    expect(screen.queryByText(/waiting for review/)).not.toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Review" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: /waiting/ })).not.toBeInTheDocument();
  });

  it("shows the badge with the count when proof points are waiting", async () => {
    mocks.listCandidates.mockResolvedValue(ok({ items: [], total: 7 }));
    renderScreen();

    const tab = await screen.findByRole("tab", { name: "Review, 7 waiting" });

    expect(within(tab).getByText("7")).toBeInTheDocument();
  });

  it("separates the page tabs from the Status chips", async () => {
    renderScreen();
    await screen.findByText("Implementation");

    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
      "Items",
      "Review",
      "Sources",
    ]);
    expect(screen.getByRole("radiogroup", { name: "Item status" })).toBeInTheDocument();
    expect(screen.getAllByRole("radio").map((radio) => radio.textContent)).toEqual([
      "All",
      "Draft",
      "Approved",
      "Retired",
    ]);
  });
});

describe("the rep view", () => {
  it("shows a rep none of the admin elements", async () => {
    mocks.role = "rep";
    mocks.listCandidates.mockResolvedValue(ok({ items: [], total: 9 }));
    renderScreen();

    expect(await screen.findByText("Implementation")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Add/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab")).not.toBeInTheDocument();
    expect(screen.queryByText(/waiting for review/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Review now" })).not.toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(mocks.listCandidates).not.toHaveBeenCalled();
  });
});
