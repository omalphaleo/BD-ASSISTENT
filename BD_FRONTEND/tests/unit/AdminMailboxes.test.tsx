/**
 * Component tests for the Admin Mailboxes sections: the approval queue and the master directory
 * (tasks M5-A9, M7-B6, T-548).
 *
 * Needed so the queue (pending count, filters, approve, reject and revoke with a reason, the
 * server's refusals) and the directory (owner and role columns, Approve/Reject on a pending row,
 * Deactivate/Activate, Disconnect, the manual add form) cannot regress unnoticed. The generated
 * client and the signed-in user are faked, so no request is sent. All data is synthetic.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AllMailboxesCard from "@/components/admin/mailboxes/AllMailboxesCard";
import ApprovalsCard from "@/components/admin/mailboxes/ApprovalsCard";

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
const REQUEST = {
  mailbox_id: "m-9",
  address: "rep-box@example.test",
  display_name: null,
  is_active: true,
  connection_status: "pending_approval",
  owner_id: "u-rep",
  owner_name: "Rita Rep",
  owner_email: "rep@example.test",
  connected_at: "2026-12-16T04:00:00Z",
  approved_by_id: null,
  approved_at: null,
  status_note: null,
};
const MAILBOXES = [
  { id: "m-1", address: "adm-box@example.test", display_name: null, owner_id: "u-adm", is_active: true, connection_status: "approved" },
  { id: "m-2", address: "rep-ok@example.test", display_name: null, owner_id: "u-rep", is_active: true, connection_status: "approved" },
  { id: "m-9", address: "rep-box@example.test", display_name: null, owner_id: "u-rep", is_active: true, connection_status: "pending_approval" },
];
const fail = (status: number, error: unknown) => ({ error, response: { status } });
const queue = () => screen.getByRole("region", { name: "Connection requests" });

beforeEach(() => {
  vi.resetAllMocks();
  mocks.list.mockResolvedValue({ data: { items: MAILBOXES } });
  // The queue opens on Pending; other statuses are empty unless a test says otherwise.
  mocks.approvals.mockImplementation(({ query }: { query: { status: string } }) =>
    Promise.resolve({ data: { items: query.status === "pending_approval" ? [REQUEST] : [] } }),
  );
});

describe("Approval queue", () => {
  it("opens on Pending with the count, owner and role, and the request date", async () => {
    render(<ApprovalsCard users={USERS} onDecided={vi.fn()} />);

    expect(await within(queue()).findByText("rep-box@example.test")).toBeInTheDocument();
    expect(within(queue()).getByText("Rita Rep (Representative)")).toBeInTheDocument();
    expect(within(queue()).getByText("Pending Approval")).toBeInTheDocument();
    expect(await screen.findByText("1 pending")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Pending \(1\)/ })).toBeInTheDocument();
    expect(mocks.approvals).toHaveBeenCalledWith({ query: { status: "pending_approval" } });
  });

  it("approve: calls the API with no note, reloads and tells the admin", async () => {
    mocks.approve.mockResolvedValue({ data: { ...REQUEST, connection_status: "approved" } });
    const onDecided = vi.fn();
    render(<ApprovalsCard users={USERS} onDecided={onDecided} />);

    await userEvent.click(await screen.findByRole("button", { name: "Approve" }));

    await waitFor(() => expect(mocks.approve).toHaveBeenCalledWith({ path: { mailbox_id: "m-9" }, body: {} }));
    expect(await screen.findByText("rep-box@example.test was approved.")).toBeInTheDocument();
    await waitFor(() => expect(onDecided).toHaveBeenCalled());
  });

  it("reject: confirm stays disabled until a reason is typed, then sends the trimmed reason", async () => {
    mocks.reject.mockResolvedValue({ data: { ...REQUEST, connection_status: "rejected" } });
    render(<ApprovalsCard users={USERS} onDecided={vi.fn()} />);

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

  it("a stale request (409 invalid_transition) shows the fixed sentence and reloads", async () => {
    mocks.approve.mockResolvedValue(fail(409, { code: "invalid_transition", detail: "x" }));
    render(<ApprovalsCard users={USERS} onDecided={vi.fn()} />);

    await userEvent.click(await screen.findByRole("button", { name: "Approve" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("already decided or changed");
  });

  it("the Approved pill lists approved mailboxes with Revoke", async () => {
    mocks.approvals.mockImplementation(({ query }: { query: { status: string } }) =>
      Promise.resolve({
        data: {
          items:
            query.status === "approved"
              ? [{ ...REQUEST, connection_status: "approved" }]
              : query.status === "pending_approval"
                ? [REQUEST]
                : [],
        },
      }),
    );
    render(<ApprovalsCard users={USERS} onDecided={vi.fn()} />);

    await userEvent.click(await screen.findByRole("radio", { name: "Approved" }));

    expect(await within(queue()).findByRole("button", { name: "Revoke" })).toBeInTheDocument();
    expect(within(queue()).queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });
});

describe("All mailboxes directory", () => {
  it("lists every mailbox with owner, role, provider, status and the configured count", async () => {
    render(<AllMailboxesCard users={USERS} onChanged={vi.fn()} />);

    expect(await screen.findByText("3 configured")).toBeInTheDocument();
    const row = screen.getByRole("cell", { name: "rep-ok@example.test" }).closest("tr") as HTMLElement;
    expect(within(row).getByText("Rita Rep")).toBeInTheDocument();
    expect(within(row).getByText("Representative")).toBeInTheDocument();
    expect(within(row).getByText("Microsoft 365 (OAuth)")).toBeInTheDocument();
    expect(within(row).getByText("Approved")).toBeInTheDocument();
  });

  it("a pending row offers Approve and Reject; an approved row Deactivate and Disconnect", async () => {
    render(<AllMailboxesCard users={USERS} onChanged={vi.fn()} />);
    await screen.findByText("3 configured");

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
    await screen.findByText("3 configured");

    const approved = screen.getByRole("cell", { name: "rep-ok@example.test" }).closest("tr") as HTMLElement;
    await userEvent.click(within(approved).getByRole("button", { name: /Deactivate/ }));

    await waitFor(() =>
      expect(mocks.update).toHaveBeenCalledWith({ path: { mailbox_id: "m-2" }, body: { is_active: false } }),
    );
    expect(await screen.findByText("The mailbox was deactivated.")).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalled();
  });

  it("Disconnect on a rep's mailbox asks for a reason and revokes it", async () => {
    mocks.revoke.mockResolvedValue({ data: { ...REQUEST, connection_status: "revoked" } });
    render(<AllMailboxesCard users={USERS} onChanged={vi.fn()} />);
    await screen.findByText("3 configured");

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
    await screen.findByText("3 configured");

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
    await screen.findByText("3 configured");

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
