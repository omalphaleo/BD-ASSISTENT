/**
 * Component tests for the Unassigned leads screen (task M3-B3).
 *
 * Needed so listing, searching, selecting, the confirm step of a bulk assignment and the display
 * of the server's refusals cannot regress unnoticed. The generated API client is faked, so no
 * request is sent, and every lead below is synthetic. Permissions stay on the server: the screen
 * and its buttons are always shown and a 403 is only displayed.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import UnassignedScreen from "@/components/lead/UnassignedScreen";

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  assign: vi.fn(),
  owners: vi.fn(),
}));

vi.mock("@/lib/api-client", () => ({
  listUnassignedPeopleUnassignedGet: mocks.list,
  assignOwnerInBulkPeopleOwnerPost: mocks.assign,
  getAssignableUsersImportsAssignableUsersGet: mocks.owners,
}));

const jane = {
  id: "p1",
  first_name: "Jane",
  last_name: "Doe",
  title: "CTO",
  company_name: "Acme",
  created_at: "2026-11-26T10:00:00Z",
};
const sam = { ...jane, id: "p2", first_name: "Sam", last_name: null, title: null, company_name: null };

function page(items: unknown[]) {
  return { data: { items, total: items.length, limit: 25, offset: 0 }, response: { status: 200 } };
}

function failure(status: number, error: unknown = {}) {
  return { error, response: { status } };
}

beforeEach(() => {
  vi.resetAllMocks();
  mocks.list.mockResolvedValue(page([jane, sam]));
  mocks.owners.mockResolvedValue({
    data: [{ id: "u1", email: "rep@x.example" }],
    response: { status: 200 },
  });
});

/** Renders the screen, waits for the rows and the owner list, and returns the user. */
async function renderReady() {
  const user = userEvent.setup();
  render(<UnassignedScreen />);
  await screen.findByText("Jane Doe");
  await screen.findByRole("option", { name: "rep@x.example" });
  return user;
}

describe("list", () => {
  it("lists the unassigned leads with title and company, linking to the lead page", async () => {
    render(<UnassignedScreen />);

    const link = await screen.findByRole("link", { name: "Jane Doe" });
    expect(link).toHaveAttribute("href", "/leads/p1");
    expect(screen.getByText("Acme")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Sam" })).toBeInTheDocument();
    expect(mocks.list).toHaveBeenCalledWith({
      query: { search: undefined, limit: 25, offset: 0 },
    });
  });

  it("an empty answer says no unassigned leads match", async () => {
    mocks.list.mockResolvedValue(page([]));
    render(<UnassignedScreen />);

    expect(await screen.findByText("No unassigned leads match.")).toBeInTheDocument();
  });

  it("searching asks the server with the text", async () => {
    const user = userEvent.setup();
    render(<UnassignedScreen />);
    await screen.findByText("Jane Doe");

    const form = screen.getByRole("form", { name: "Search unassigned leads" });
    await user.type(within(form).getByLabelText("Search name, title or company"), "acme");
    await user.click(within(form).getByRole("button", { name: "Search" }));

    await waitFor(() =>
      expect(mocks.list).toHaveBeenLastCalledWith({
        query: { search: "acme", limit: 25, offset: 0 },
      }),
    );
  });

  it("a refused load shows the message and no table", async () => {
    mocks.list.mockResolvedValue(failure(403));
    render(<UnassignedScreen />);

    expect((await screen.findByRole("alert")).textContent).toContain("Not permitted");
    expect(screen.queryByRole("table")).toBeNull();
  });
});

describe("assign", () => {
  it("the Assign button waits for a selection and an owner", async () => {
    const user = await renderReady();
    const button = screen.getByRole("button", { name: "Assign selected" });
    expect(button).toBeDisabled();

    await user.click(screen.getByRole("checkbox", { name: "Select Jane Doe" }));
    expect(button).toBeDisabled();
    await user.selectOptions(screen.getByLabelText("Assign to"), "u1");

    expect(button).toBeEnabled();
  });

  it("needs a second click, then sends the selected leads and the owner", async () => {
    mocks.assign.mockResolvedValue({ data: { assigned: 2, unchanged: 0 }, response: { status: 200 } });
    const user = await renderReady();

    await user.click(screen.getByRole("checkbox", { name: "Select all leads on this page" }));
    await user.selectOptions(screen.getByLabelText("Assign to"), "u1");
    await user.click(screen.getByRole("button", { name: "Assign selected" }));
    expect(mocks.assign).not.toHaveBeenCalled();
    expect(screen.getByText("Assign 2 leads to rep@x.example?")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Confirm assign" }));

    await waitFor(() =>
      expect(mocks.assign).toHaveBeenCalledWith({
        body: { person_ids: ["p1", "p2"], owner_id: "u1" },
      }),
    );
    expect(await screen.findByText("Assigned 2 leads.")).toBeInTheDocument();
    expect(mocks.list.mock.calls.length).toBeGreaterThan(1);
  });

  it("'Keep editing' cancels the confirmation without calling the server", async () => {
    const user = await renderReady();
    await user.click(screen.getByRole("checkbox", { name: "Select Jane Doe" }));
    await user.selectOptions(screen.getByLabelText("Assign to"), "u1");

    await user.click(screen.getByRole("button", { name: "Assign selected" }));
    await user.click(screen.getByRole("button", { name: "Keep editing" }));

    expect(mocks.assign).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Assign selected" })).toBeInTheDocument();
  });

  it("403: the refusal is only displayed; the button was shown to this user anyway", async () => {
    mocks.assign.mockResolvedValue(failure(403));
    const user = await renderReady();
    await user.click(screen.getByRole("checkbox", { name: "Select Jane Doe" }));
    await user.selectOptions(screen.getByLabelText("Assign to"), "u1");
    await user.click(screen.getByRole("button", { name: "Assign selected" }));
    await user.click(screen.getByRole("button", { name: "Confirm assign" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Not permitted");
    expect(alert.textContent).not.toMatch(/rep|manager|admin/i);
  });

  it("404 shows the message, clears the selection and reloads the list", async () => {
    mocks.assign.mockResolvedValue(failure(404));
    const user = await renderReady();
    const callsBefore = mocks.list.mock.calls.length;
    await user.click(screen.getByRole("checkbox", { name: "Select Jane Doe" }));
    await user.selectOptions(screen.getByLabelText("Assign to"), "u1");
    await user.click(screen.getByRole("button", { name: "Assign selected" }));
    await user.click(screen.getByRole("button", { name: "Confirm assign" }));

    expect((await screen.findByRole("alert")).textContent).toContain("no longer exists");
    await waitFor(() => expect(mocks.list.mock.calls.length).toBeGreaterThan(callsBefore));
    expect(screen.getByRole("checkbox", { name: "Select Jane Doe" })).not.toBeChecked();
  });
});
