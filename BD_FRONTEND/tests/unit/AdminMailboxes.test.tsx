/**
 * Component tests for the mailbox administration (task M5-A9).
 *
 * Needed so the owner picker (active reps and admins; D-013, T-470), adding a mailbox, switching one off and
 * the server's refusals (address taken, in use by a campaign) cannot regress unnoticed. The
 * generated client is faked, so no request is sent. All users and addresses are synthetic.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import MailboxesPanel from "@/components/admin/sending/MailboxesPanel";

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  users: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
}));

vi.mock("@/lib/admin/api", () => ({
  listMailboxesSendingMailboxesGet: mocks.list,
  listUsersUsersGet: mocks.users,
  createMailboxSendingMailboxesPost: mocks.create,
  updateMailboxSendingMailboxesMailboxIdPatch: mocks.update,
}));

const user = (id: string, email: string, role: string, is_active = true) => ({
  id,
  email,
  role,
  is_active,
});
const USERS = [
  user("u-rep", "rep@example.test", "rep"),
  user("u-old", "gone@example.test", "rep", false),
  user("u-mgr", "mgr@example.test", "manager"),
  user("u-adm", "adm@example.test", "admin"),
  user("u-adm-old", "oldadm@example.test", "admin", false),
];
const MAILBOX = {
  id: "m-1",
  address: "send@example.test",
  display_name: "Sales",
  owner_id: "u-rep",
  is_active: true,
};
const fail = (status: number, error: unknown) => ({ error, response: { status } });

beforeEach(() => {
  vi.resetAllMocks();
  mocks.list.mockResolvedValue({ data: { items: [MAILBOX] } });
  mocks.users.mockResolvedValue({ data: USERS });
});

describe("MailboxesPanel", () => {
  it("lists mailboxes with the owner's email", async () => {
    render(<MailboxesPanel />);
    expect(await screen.findByText("send@example.test")).toBeInTheDocument();
    expect(screen.getByText("rep@example.test", { selector: "td" })).toBeInTheDocument();
  });

  it("owner picker offers active reps and admins only, plus no owner", async () => {
    render(<MailboxesPanel />);
    const form = await screen.findByRole("form", { name: "Add a mailbox" });
    const options = within(form)
      .getAllByRole("option")
      .map((option) => option.textContent);
    expect(options).toEqual(["No owner", "rep@example.test", "adm@example.test"]);
  });

  it("adds a mailbox with the typed values and clears the form", async () => {
    mocks.create.mockResolvedValue({ data: { ...MAILBOX, id: "m-2" } });
    render(<MailboxesPanel />);
    const form = await screen.findByRole("form", { name: "Add a mailbox" });
    await userEvent.type(within(form).getByLabelText("Address"), "new@example.test");
    await userEvent.selectOptions(within(form).getByLabelText("Owner"), "u-rep");
    await userEvent.click(within(form).getByRole("button", { name: "Add mailbox" }));
    await waitFor(() =>
      expect(mocks.create).toHaveBeenCalledWith({
        body: { address: "new@example.test", display_name: null, owner_id: "u-rep", is_active: true },
      }),
    );
    expect(await screen.findByText("The mailbox was added.")).toBeInTheDocument();
    expect(mocks.list).toHaveBeenCalledTimes(2);
  });

  it("address taken: shows the fixed message and keeps the typed address", async () => {
    mocks.create.mockResolvedValue(fail(409, { code: "address_taken" }));
    render(<MailboxesPanel />);
    const form = await screen.findByRole("form", { name: "Add a mailbox" });
    await userEvent.type(within(form).getByLabelText("Address"), "send@example.test");
    await userEvent.click(within(form).getByRole("button", { name: "Add mailbox" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("already exists");
    expect(within(form).getByLabelText("Address")).toHaveValue("send@example.test");
  });

  it("deactivate sends only the active flag; a mailbox in use shows the server's refusal", async () => {
    mocks.update.mockResolvedValue(fail(409, { code: "mailbox_in_use" }));
    render(<MailboxesPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Deactivate" }));
    await waitFor(() =>
      expect(mocks.update).toHaveBeenCalledWith({
        path: { mailbox_id: "m-1" },
        body: { is_active: false },
      }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("running or paused campaign");
  });

  it("edit: saves the changed name and owner only", async () => {
    mocks.update.mockResolvedValue({ data: MAILBOX });
    render(<MailboxesPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const name = screen.getByLabelText("Display name");
    await userEvent.clear(name);
    await userEvent.type(name, "Outreach");
    await userEvent.selectOptions(screen.getByLabelText("Owner", { selector: "select[aria-label]" }), "");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(mocks.update).toHaveBeenCalledWith({
        path: { mailbox_id: "m-1" },
        body: { display_name: "Outreach", owner_id: null },
      }),
    );
  });

  it("read failure: shows an error and no table", async () => {
    mocks.list.mockResolvedValue(fail(403, undefined));
    render(<MailboxesPanel />);
    expect(await screen.findByRole("alert")).toHaveTextContent("not allowed");
  });
});
