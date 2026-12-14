/**
 * Component tests for the Opt-outs screen (task M3-B1).
 *
 * Needed so listing, filtering, adding and removing (with its confirm step and reason) and the
 * display of the server's refusals cannot regress unnoticed. The generated API client is faked,
 * so no request is sent, and every row below is synthetic. Permissions stay on the server: the
 * buttons are always shown and a 403 is only displayed.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import OptOutsScreen from "@/components/optouts/OptOutsScreen";

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  add: vi.fn(),
  remove: vi.fn(),
}));

vi.mock("@/lib/api-client", () => ({
  listOptOutsOptOutsGet: mocks.list,
  addOptOutOptOutsPost: mocks.add,
  removeOptOutOptOutsOptOutIdRemovePost: mocks.remove,
}));

const active = {
  id: "o1",
  email: "jane@acme.example",
  source: "manual",
  reason: "asked to stop",
  created_by: null,
  created_at: "2026-11-26T10:00:00Z",
  removed_at: null,
  removed_by: null,
  removal_reason: null,
  is_active: true,
};
const removed = {
  ...active,
  id: "o2",
  email: "old@acme.example",
  removed_at: "2026-11-27T09:00:00Z",
  removal_reason: "agreed by phone",
  is_active: false,
};

function page(items: unknown[]) {
  return { data: { items, total: items.length, limit: 25, offset: 0 }, response: { status: 200 } };
}

function failure(status: number, error: unknown = {}) {
  return { error, response: { status } };
}

beforeEach(() => {
  vi.resetAllMocks();
  mocks.list.mockResolvedValue(page([active]));
});

describe("list and filters", () => {
  it("lists active opt-outs on start", async () => {
    render(<OptOutsScreen />);

    expect(await screen.findByText("jane@acme.example")).toBeInTheDocument();
    // The same label is also a filter choice, so look inside the table only.
    expect(within(screen.getByRole("table")).getByText("Added by hand")).toBeInTheDocument();
    expect(mocks.list).toHaveBeenCalledWith({
      query: {
        search: undefined,
        reason: undefined,
        source: undefined,
        status: "active",
        created_from: undefined,
        created_to: undefined,
        limit: 25,
        offset: 0,
      },
    });
  });

  it("an empty answer says no opt-outs match", async () => {
    mocks.list.mockResolvedValue(page([]));
    render(<OptOutsScreen />);

    expect(await screen.findByText("No opt-outs match this filter.")).toBeInTheDocument();
  });

  it("searching asks the server with the typed filters", async () => {
    const user = userEvent.setup();
    render(<OptOutsScreen />);
    await screen.findByText("jane@acme.example");

    const form = screen.getByRole("form", { name: "Filter opt-outs" });
    await user.type(within(form).getByLabelText("Address contains"), "acme");
    await user.selectOptions(within(form).getByLabelText("Status"), "all");
    await user.selectOptions(within(form).getByLabelText("Source"), "reply");
    await user.click(within(form).getByRole("button", { name: "Search" }));

    await waitFor(() =>
      expect(mocks.list).toHaveBeenLastCalledWith({
        query: expect.objectContaining({ search: "acme", status: "all", source: "reply", offset: 0 }),
      }),
    );
  });

  it("a removed row shows when and why and has no Remove button", async () => {
    mocks.list.mockResolvedValue(page([removed]));
    render(<OptOutsScreen />);

    expect(await screen.findByText("Removed 27 Nov 2026: agreed by phone")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Remove/ })).toBeNull();
  });

  it("a refused load shows the message and no table", async () => {
    mocks.list.mockResolvedValue(failure(403));
    render(<OptOutsScreen />);

    expect((await screen.findByRole("alert")).textContent).toContain("Not permitted");
    expect(screen.queryByRole("table")).toBeNull();
  });
});

describe("add", () => {
  it("sends the typed address, a blank reason as null, and refreshes", async () => {
    mocks.add.mockResolvedValue({ data: active, response: { status: 201 } });
    const user = userEvent.setup();
    render(<OptOutsScreen />);
    await screen.findByText("jane@acme.example");

    const form = screen.getByRole("form", { name: "Add opt-out" });
    await user.type(within(form).getByLabelText("Email address"), "New@Example.com");
    await user.click(within(form).getByRole("button", { name: "Add opt-out" }));

    await waitFor(() =>
      expect(mocks.add).toHaveBeenCalledWith({ body: { email: "New@Example.com", reason: null } }),
    );
    expect(await screen.findByText("Opt-out added.")).toBeInTheDocument();
    expect(mocks.list.mock.calls.length).toBeGreaterThan(1);
  });

  it("409 shows the server's fixed message", async () => {
    mocks.add.mockResolvedValue(failure(409, { detail: "This address is already opted out." }));
    const user = userEvent.setup();
    render(<OptOutsScreen />);
    await screen.findByText("jane@acme.example");

    const form = screen.getByRole("form", { name: "Add opt-out" });
    await user.type(within(form).getByLabelText("Email address"), "jane@acme.example");
    await user.click(within(form).getByRole("button", { name: "Add opt-out" }));

    expect((await screen.findByRole("alert")).textContent).toContain("already opted out");
  });
});

describe("remove", () => {
  it("needs a second click and sends the reason", async () => {
    mocks.remove.mockResolvedValue({ data: removed, response: { status: 200 } });
    const user = userEvent.setup();
    render(<OptOutsScreen />);
    await screen.findByText("jane@acme.example");

    await user.click(screen.getByRole("button", { name: "Remove jane@acme.example" }));
    expect(mocks.remove).not.toHaveBeenCalled();
    await user.type(
      screen.getByLabelText("Reason for removing jane@acme.example"),
      "customer asked",
    );
    await user.click(screen.getByRole("button", { name: "Confirm remove" }));

    await waitFor(() =>
      expect(mocks.remove).toHaveBeenCalledWith({
        path: { opt_out_id: "o1" },
        body: { reason: "customer asked" },
      }),
    );
    expect(await screen.findByText(/Opt-out removed/)).toBeInTheDocument();
  });

  it("'Keep opted out' cancels without calling the server", async () => {
    const user = userEvent.setup();
    render(<OptOutsScreen />);
    await screen.findByText("jane@acme.example");

    await user.click(screen.getByRole("button", { name: "Remove jane@acme.example" }));
    await user.click(screen.getByRole("button", { name: "Keep opted out" }));

    expect(mocks.remove).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Remove jane@acme.example" })).toBeInTheDocument();
  });

  it("403: the refusal is only displayed; the button was shown to this user anyway", async () => {
    mocks.remove.mockResolvedValue(failure(403));
    const user = userEvent.setup();
    render(<OptOutsScreen />);
    await screen.findByText("jane@acme.example");

    await user.click(screen.getByRole("button", { name: "Remove jane@acme.example" }));
    await user.click(screen.getByRole("button", { name: "Confirm remove" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Not permitted");
    expect(alert.textContent).not.toMatch(/rep|manager|admin/i);
  });

  it("404 shows the message and refreshes the list", async () => {
    mocks.remove.mockResolvedValue(failure(404));
    const user = userEvent.setup();
    render(<OptOutsScreen />);
    await screen.findByText("jane@acme.example");
    const callsBefore = mocks.list.mock.calls.length;

    await user.click(screen.getByRole("button", { name: "Remove jane@acme.example" }));
    await user.click(screen.getByRole("button", { name: "Confirm remove" }));

    expect((await screen.findByRole("alert")).textContent).toContain("no longer exists");
    await waitFor(() => expect(mocks.list.mock.calls.length).toBeGreaterThan(callsBefore));
  });
});
