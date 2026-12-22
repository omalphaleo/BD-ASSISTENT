/**
 * Component tests for the Admin Mailboxes directory with its status tabs (approval queue merged in, T-612)
 * (tasks M5-A9, M7-B6, T-548, T-612).
 *
 * Needed so the status tabs (Pending count, read-only Rejected and Revoked), the decisions (approve, reject
 * and revoke with a reason, the server refusals) and the directory (owner, role and date columns,
 * Approve/Reject on a pending row, Deactivate/Activate, Disconnect, the manual add form) cannot regress unnoticed. The generated
 * client and the signed-in user are faked, so no request is sent. All data is synthetic.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AllMailboxesCard from "@/components/admin/mailboxes/AllMailboxesCard";

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  approvals: vi.fn(),
  approve: vi.fn(),
  reject: vi.fn(),
  revoke: vi.fn(),
  disconnect: vi.fn(),
}));

// Stand-ins for the generated client: each test sets what the server answers.
vi.mock("@/lib/admin/mailboxes-api", () => ({
  listApprovalsMailboxApprovalsGet: mocks.approvals,
  approveMailboxApprovalsMailboxIdApprovePost: mocks.approve,
  rejectMailboxApprovalsMailboxIdRejectPost: mocks.reject,
  revokeMailboxApprovalsMailboxIdRevokePost: mocks.revoke,
}));
vi.mock("@/lib/admin/api", () => ({
  listMailboxesSendingMailboxesGet: mocks.list,
  createMailboxSendingMailboxesPost: mocks.create,
  updateMailboxSendingMailboxesMailboxIdPatch: mocks.update,
}));
vi.mock("@/lib/mailboxes/use-mailboxes", () => ({ disconnectMailbox: mocks.disconnect }));
vi.mock("@/lib/auth-context", () => ({ useCurrentUser: () => ({ id: "u-adm", role: "admin", email: "adm@example.test" }) }));

const USERS = [
  { id: "u-rep", name: "Rita Rep", email: "rep@example.test", role: "rep" },
  { id: "u-adm", name: null, email: "adm@example.test", role: "admin" },
];
const MAILBOXES = [
  { id: "m-1", address: "adm-box@example.test", display_name: null, owner_id: "u-adm", is_active: true, connection_status: "approved", created_at: "2026-12-10T04:00:00Z" },
  { id: "m-2", address: "rep-ok@example.test", display_name: null, owner_id: "u-rep", is_active: true, connection_status: "approved", created_at: "2026-12-10T04:00:00Z" },
  { id: "m-9", address: "rep-box@example.test", display_name: null, owner_id: "u-rep", is_active: true, connection_status: "pending_approval", created_at: "2026-12-16T04:00:00Z" },
];
const fail = (status: number, error: unknown) => ({ error, response: { status } });
/** The card opens on Pending while requests wait; this switches to the All tab to see every row. */
async function showAll() {
  await userEvent.click(await screen.findByRole("radio", { name: "All" }));
}

beforeEach(() => {
  vi.resetAllMocks();
  mocks.list.mockResolvedValue({ data: { items: MAILBOXES } });
});

describe("Status tabs", () => {
  it("opens on Pending (with the count) while a request waits and lists only pending rows", async () => {
    render(<AllMailboxesCard users={USERS} />);

    expect(await screen.findByRole("radio", { name: /Pending \(1\)/ })).toBeChecked();
    expect(screen.getByRole("cell", { name: "rep-box@example.test" })).toBeInTheDocument();
    expect(screen.queryByText("rep-ok@example.test")).not.toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Date" })).toBeInTheDocument();
  });

  it("opens on All when nothing is pending", async () => {
    mocks.list.mockResolvedValue({ data: { items: MAILBOXES.slice(0, 2) } });
    render(<AllMailboxesCard users={USERS} />);

    expect(await screen.findByRole("radio", { name: "All" })).toBeChecked();
    // The owner cell repeats the owner's email visually hidden, so find the address by its own cell.
    expect(screen.getByRole("cell", { name: "rep-ok@example.test" })).toBeInTheDocument();
  });

  it("the Approved tab lists approved mailboxes with Deactivate and Disconnect, not Approve", async () => {
    render(<AllMailboxesCard users={USERS} />);

    await userEvent.click(await screen.findByRole("radio", { name: "Approved" }));

    const row = screen.getByRole("cell", { name: "rep-ok@example.test" }).closest("tr") as HTMLElement;
    expect(within(row).getByRole("button", { name: /Deactivate/ })).toBeInTheDocument();
    expect(within(row).getByRole("button", { name: /Disconnect/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });

  it("Rejected and Revoked rows are read-only: status badge, no action buttons", async () => {
    mocks.list.mockResolvedValue({
      data: { items: [{ ...MAILBOXES[2], id: "m-5", address: "gone@example.test", connection_status: "revoked" }] },
    });
    render(<AllMailboxesCard users={USERS} />);

    const row = (await screen.findByRole("cell", { name: "gone@example.test" })).closest("tr") as HTMLElement;
    expect(within(row).getByText("Revoked")).toBeInTheDocument();
    expect(within(row).queryByRole("button")).not.toBeInTheDocument();
  });

  it("a disconnected mailbox is in no tab but Revoked, as Disconnected with no action", async () => {
    const gone = { ...MAILBOXES[1], id: "m-6", address: "left@example.test", connection_status: "not_connected", is_disconnected: true };
    const manual = { ...MAILBOXES[1], id: "m-7", address: "manual@example.test", connection_status: "not_connected", is_disconnected: false };
    mocks.list.mockResolvedValue({ data: { items: [gone, manual] } });
    render(<AllMailboxesCard users={USERS} />);

    // All: the hand-added mailbox stays and keeps its toggle; the disconnected one is gone.
    const manualRow = (await screen.findByRole("cell", { name: "manual@example.test" })).closest("tr") as HTMLElement;
    expect(within(manualRow).getByRole("button", { name: /Deactivate/ })).toBeInTheDocument();
    expect(screen.queryByText("left@example.test")).not.toBeInTheDocument();
    for (const name of [/Pending \(0\)/, "Approved", "Rejected"]) {
      await userEvent.click(screen.getByRole("radio", { name }));
      expect(screen.queryByText("left@example.test")).not.toBeInTheDocument();
    }

    await userEvent.click(screen.getByRole("radio", { name: "Revoked" }));
    const row = screen.getByRole("cell", { name: "left@example.test" }).closest("tr") as HTMLElement;
    expect(within(row).getByText("Disconnected")).toBeInTheDocument();
    expect(within(row).queryByRole("button")).not.toBeInTheDocument();
    expect(screen.queryByText("manual@example.test")).not.toBeInTheDocument();
  });

  it("approve: calls the API with no note and tells the admin", async () => {
    mocks.approve.mockResolvedValue({ data: { ...MAILBOXES[2], connection_status: "approved" } });
    render(<AllMailboxesCard users={USERS} />);

    await userEvent.click(await screen.findByRole("button", { name: "Approve" }));

    await waitFor(() => expect(mocks.approve).toHaveBeenCalledWith({ path: { mailbox_id: "m-9" }, body: {} }));
    expect(await screen.findByText("rep-box@example.test was approved.")).toBeInTheDocument();
  });

  it("reject: confirm stays disabled until a reason is typed, then sends the trimmed reason", async () => {
    mocks.reject.mockResolvedValue({ data: { ...MAILBOXES[2], connection_status: "rejected" } });
    render(<AllMailboxesCard users={USERS} />);

    await userEvent.click(await screen.findByRole("button", { name: "Reject" }));
    const dialog = await screen.findByRole("dialog");
    const confirm = within(dialog).getByRole("button", { name: "Reject" });
    expect(confirm).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "  Not a sending address  ");
    await userEvent.click(confirm);

    await waitFor(() =>
      expect(mocks.reject).toHaveBeenCalledWith({ path: { mailbox_id: "m-9" }, body: { note: "Not a sending address" } }),
    );
  });

  it("a stale request (409 invalid_transition) shows the fixed sentence", async () => {
    mocks.approve.mockResolvedValue(fail(409, { code: "invalid_transition", detail: "x" }));
    render(<AllMailboxesCard users={USERS} />);

    await userEvent.click(await screen.findByRole("button", { name: "Approve" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("already decided or changed");
  });
});

describe("All mailboxes directory", () => {
  it("lists every mailbox with owner, role, provider, status and the configured count", async () => {
    render(<AllMailboxesCard users={USERS} onChanged={vi.fn()} />);

    await showAll();
    // The "N configured" badge was replaced by the status tabs (T-612); the directory still lists all three.
    expect(screen.getAllByRole("row")).toHaveLength(4); // header + three mailboxes
    const row = screen.getByRole("cell", { name: "rep-ok@example.test" }).closest("tr") as HTMLElement;
    expect(within(row).getByText("Rita Rep")).toBeInTheDocument();
    expect(within(row).getByText("User")).toBeInTheDocument();
    expect(within(row).getByText("Microsoft 365 (OAuth)")).toBeInTheDocument();
    expect(within(row).getByText("Approved")).toBeInTheDocument();
  });

  it("a pending row offers Approve and Reject; an approved row Deactivate and Disconnect", async () => {
    render(<AllMailboxesCard users={USERS} onChanged={vi.fn()} />);
    await showAll();

    const pending = screen.getByRole("cell", { name: "rep-box@example.test" }).closest("tr") as HTMLElement;
    expect(within(pending).getByRole("button", { name: "Approve" })).toBeInTheDocument();
    expect(within(pending).getByRole("button", { name: "Reject" })).toBeInTheDocument();
    expect(within(pending).queryByRole("button", { name: /Deactivate/ })).not.toBeInTheDocument();
    const approved = screen.getByRole("cell", { name: "rep-ok@example.test" }).closest("tr") as HTMLElement;
    expect(within(approved).getByRole("button", { name: /Deactivate/ })).toBeInTheDocument();
    expect(within(approved).getByRole("button", { name: /Disconnect/ })).toBeInTheDocument();
  });

  it("Deactivate sends is_active false and reloads the directory", async () => {
    mocks.update.mockResolvedValue({ data: { ...MAILBOXES[1], is_active: false } });
    const onChanged = vi.fn();
    render(<AllMailboxesCard users={USERS} onChanged={onChanged} />);
    await showAll();

    const approved = screen.getByRole("cell", { name: "rep-ok@example.test" }).closest("tr") as HTMLElement;
    await userEvent.click(within(approved).getByRole("button", { name: /Deactivate/ }));

    await waitFor(() =>
      expect(mocks.update).toHaveBeenCalledWith({ path: { mailbox_id: "m-2" }, body: { is_active: false } }),
    );
    expect(await screen.findByText("The mailbox was deactivated.")).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalled();
  });

  it("Disconnect on a rep's mailbox asks for a reason and revokes it", async () => {
    mocks.revoke.mockResolvedValue({ data: { ...MAILBOXES[1], connection_status: "revoked" } });
    render(<AllMailboxesCard users={USERS} onChanged={vi.fn()} />);
    await showAll();

    const approved = screen.getByRole("cell", { name: "rep-ok@example.test" }).closest("tr") as HTMLElement;
    await userEvent.click(within(approved).getByRole("button", { name: /Disconnect/ }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "Left the team");
    await userEvent.click(within(dialog).getByRole("button", { name: "Revoke" }));

    await waitFor(() =>
      expect(mocks.revoke).toHaveBeenCalledWith({ path: { mailbox_id: "m-2" }, body: { note: "Left the team" } }),
    );
  });

  it("Disconnect on the admin's own mailbox confirms, then uses the plain disconnect", async () => {
    mocks.disconnect.mockResolvedValue({ ok: true });
    render(<AllMailboxesCard users={USERS} onChanged={vi.fn()} />);
    await showAll();

    const own = screen.getByRole("cell", { name: "adm-box@example.test" }).closest("tr") as HTMLElement;
    await userEvent.click(within(own).getByRole("button", { name: /Disconnect/ }));
    await userEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Disconnect" }));

    await waitFor(() => expect(mocks.disconnect).toHaveBeenCalledWith("m-1"));
    expect(mocks.revoke).not.toHaveBeenCalled();
  });

  it("read failure: shows an error and no table", async () => {
    mocks.list.mockResolvedValue(fail(403, undefined));
    render(<AllMailboxesCard users={USERS} onChanged={vi.fn()} />);

    expect(await screen.findByRole("alert")).toHaveTextContent("not allowed");
    expect(screen.queryByText("rep-ok@example.test")).not.toBeInTheDocument();
  });

  it("manual add form (mock mode) creates a mailbox with the chosen owner", async () => {
    mocks.create.mockResolvedValue({ data: MAILBOXES[0] });
    render(<AllMailboxesCard users={USERS} onChanged={vi.fn()} />);
    await showAll();

    await userEvent.type(screen.getByLabelText("Address"), "new@example.test");
    await userEvent.selectOptions(screen.getByLabelText("Owner"), "u-rep");
    await userEvent.click(screen.getByRole("button", { name: "Add mailbox" }));

    await waitFor(() =>
      expect(mocks.create).toHaveBeenCalledWith({
        body: { address: "new@example.test", display_name: null, owner_id: "u-rep", is_active: true },
      }),
    );
  });
});
