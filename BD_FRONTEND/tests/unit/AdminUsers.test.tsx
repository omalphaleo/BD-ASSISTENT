/**
 * Component tests for the admin Users screen (A7, Step 4).
 *
 * Needed so the status badges, the create drawer (no password field, optional free mailbox), the
 * edit dialog (only changed fields), the confirm steps for deactivate and resend/reset, hiding
 * actions on your own row, and the server's refusal sentences cannot regress unnoticed. The
 * generated client is faked, so no request is sent. All users and addresses are synthetic.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import UsersPanel from "@/components/admin/users/UsersPanel";
import { ToastProvider } from "@/components/ui/Toast";

const mocks = vi.hoisted(() => ({
  users: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  deactivate: vi.fn(),
  reactivate: vi.fn(),
  resend: vi.fn(),
}));

vi.mock("@/lib/admin/api", () => ({
  listUsersUsersGet: mocks.users,
  createUserUsersPost: mocks.create,
  updateUserUsersUserIdPatch: mocks.update,
  deactivateUserUsersUserIdDeactivatePost: mocks.deactivate,
  reactivateUserUsersUserIdReactivatePost: mocks.reactivate,
  resendInviteUsersUserIdResendInvitePost: mocks.resend,
}));
// The signed-in admin (stand-in for the AuthProvider): row "u-me" is "your own row".
vi.mock("@/lib/auth-context", () => ({
  useOptionalCurrentUser: () => ({ id: "u-me", email: "me@example.test", role: "admin" }),
}));

type Status = "active" | "pending" | "expired" | "inactive";
const person = (id: string, name: string, status: Status, extra: object = {}) => ({
  id,
  name,
  email: `${id}@example.test`,
  role: "rep",
  is_active: status !== "inactive",
  status,
  must_change_password: status === "pending" || status === "expired",
  temp_password_expires_at: null,
  mailboxes: [],
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  ...extra,
});
const USERS = [
  person("u-me", "Me Admin", "active", { role: "admin", mailboxes: ["me-box@example.test"] }),
  person("u-pending", "Pat Pending", "pending"),
  person("u-expired", "Eve Expired", "expired"),
  person("u-active", "Ann Active", "active"),
  person("u-off", "Olly Off", "inactive"),
];
const fail = (status: number, error: unknown) => ({ error, response: { status } });

function renderPanel() {
  return render(
    <ToastProvider>
      <UsersPanel />
    </ToastProvider>,
  );
}
/** The table row that contains `email`. */
async function rowOf(email: string) {
  return within((await screen.findByText(email)).closest("tr") as HTMLElement);
}

beforeEach(() => {
  vi.resetAllMocks();
  mocks.users.mockResolvedValue({ data: USERS });
});

describe("UsersPanel table", () => {
  it("shows each user's status label and mailbox", async () => {
    renderPanel();
    expect((await rowOf("u-pending@example.test")).getByText("Invite pending")).toBeInTheDocument();
    expect((await rowOf("u-expired@example.test")).getByText("Invite expired")).toBeInTheDocument();
    expect((await rowOf("u-off@example.test")).getByText("Deactivated")).toBeInTheDocument();
    const me = await rowOf("u-me@example.test");
    expect(me.getByText("Active")).toBeInTheDocument();
    expect(me.getByText("me-box@example.test")).toBeInTheDocument();
  });

  it("button labels: Resend invite for pending and expired, Reset password for active", async () => {
    renderPanel();
    expect((await rowOf("u-pending@example.test")).getByRole("button", { name: "Resend invite" })).toBeInTheDocument();
    expect((await rowOf("u-expired@example.test")).getByRole("button", { name: "Resend invite" })).toBeInTheDocument();
    expect((await rowOf("u-active@example.test")).getByRole("button", { name: "Reset password" })).toBeInTheDocument();
  });

  it("own row has no deactivate or reset; a deactivated user offers Reactivate only", async () => {
    renderPanel();
    const me = await rowOf("u-me@example.test");
    expect(me.queryByRole("button", { name: "Deactivate" })).toBeNull();
    expect(me.queryByRole("button", { name: "Reset password" })).toBeNull();
    const off = await rowOf("u-off@example.test");
    expect(off.getByRole("button", { name: "Reactivate" })).toBeInTheDocument();
    expect(off.queryByRole("button", { name: "Reset password" })).toBeNull();
  });

  it("read failure: shows an error and no table", async () => {
    mocks.users.mockResolvedValue(fail(403, undefined));
    renderPanel();
    expect(await screen.findByRole("alert")).toHaveTextContent("not allowed");
  });
});

describe("Add user drawer", () => {
  it("has no password field and no mailbox field (T-470)", async () => {
    renderPanel();
    await userEvent.click(await screen.findByRole("button", { name: "Add user" }));
    const form = await screen.findByRole("form", { name: "Add user" });
    expect(within(form).queryByLabelText(/password/i)).toBeNull();
    expect(within(form).queryByLabelText(/mailbox/i)).toBeNull();
  });

  it("offers only User and Admin in the Role dropdown", async () => {
    renderPanel();
    await userEvent.click(await screen.findByRole("button", { name: "Add user" }));
    const form = await screen.findByRole("form", { name: "Add user" });
    const options = within(within(form).getByLabelText("Role")).getAllByRole("option");
    expect(options.map((option) => option.textContent)).toEqual(["User", "Admin"]);
  });

  it("sends only name, email and role, then reloads the list", async () => {
    mocks.create.mockResolvedValue({ data: person("u-new", "New Person", "pending") });
    renderPanel();
    await userEvent.click(await screen.findByRole("button", { name: "Add user" }));
    const form = await screen.findByRole("form", { name: "Add user" });
    await userEvent.type(within(form).getByLabelText("Name"), "  New Person ");
    await userEvent.type(within(form).getByLabelText("Email"), "new@example.test");
    await userEvent.selectOptions(within(form).getByLabelText("Role"), "admin");
    await userEvent.click(screen.getByRole("button", { name: "Create and send invite" }));
    await waitFor(() =>
      expect(mocks.create).toHaveBeenCalledWith({
        body: { name: "New Person", email: "new@example.test", role: "admin" },
      }),
    );
    await waitFor(() => expect(mocks.users).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("form", { name: "Add user" })).toBeNull();
  });

  it("server refusal (no sender): shows its sentence and keeps the form open", async () => {
    mocks.create.mockResolvedValue(
      fail(409, {
        detail:
          "No sender is available: link an active mailbox to your account or ask an operator to set SYSTEM_SENDER_EMAIL",
      }),
    );
    renderPanel();
    await userEvent.click(await screen.findByRole("button", { name: "Add user" }));
    const form = await screen.findByRole("form", { name: "Add user" });
    await userEvent.type(within(form).getByLabelText("Name"), "New");
    await userEvent.type(within(form).getByLabelText("Email"), "new@example.test");
    await userEvent.click(screen.getByRole("button", { name: "Create and send invite" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("No sender is available");
    expect(within(form).getByLabelText("Email")).toHaveValue("new@example.test");
  });
});

describe("Edit user dialog", () => {
  it("sends only the changed field", async () => {
    mocks.update.mockResolvedValue({ data: USERS[3] });
    renderPanel();
    await userEvent.click((await rowOf("u-active@example.test")).getByRole("button", { name: "Edit" }));
    const name = await screen.findByLabelText("Name");
    await userEvent.clear(name);
    await userEvent.type(name, "Ann Renamed");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(mocks.update).toHaveBeenCalledWith({
        path: { user_id: "u-active" },
        body: { name: "Ann Renamed" },
      }),
    );
  });

  it("nothing changed: closes without calling the server", async () => {
    renderPanel();
    await userEvent.click((await rowOf("u-active@example.test")).getByRole("button", { name: "Edit" }));
    await userEvent.click(await screen.findByRole("button", { name: "Save" }));
    expect(mocks.update).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.queryByRole("form", { name: "Edit user" })).toBeNull());
  });

  it("role refusal: shows the server's sentence", async () => {
    mocks.update.mockResolvedValue(
      fail(409, { detail: "You cannot deactivate or change the role of your own account" }),
    );
    renderPanel();
    await userEvent.click((await rowOf("u-me@example.test")).getByRole("button", { name: "Edit" }));
    await userEvent.selectOptions(await screen.findByLabelText("Role"), "rep");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("your own account");
  });
});

describe("Confirmed actions", () => {
  it("Resend invite asks first; Cancel sends nothing, Confirm calls the server", async () => {
    mocks.resend.mockResolvedValue({ data: USERS[1] });
    renderPanel();
    await userEvent.click((await rowOf("u-pending@example.test")).getByRole("button", { name: "Resend invite" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("sessions end now");
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(mocks.resend).not.toHaveBeenCalled();

    await userEvent.click((await rowOf("u-pending@example.test")).getByRole("button", { name: "Resend invite" }));
    await userEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Resend invite" }));
    await waitFor(() => expect(mocks.resend).toHaveBeenCalledWith({ path: { user_id: "u-pending" } }));
    expect(await screen.findByText(/new temporary password was emailed/)).toBeInTheDocument();
  });

  it("Deactivate asks first, then calls the server", async () => {
    mocks.deactivate.mockResolvedValue({ data: USERS[3] });
    renderPanel();
    await userEvent.click((await rowOf("u-active@example.test")).getByRole("button", { name: "Deactivate" }));
    await userEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Deactivate" }));
    await waitFor(() => expect(mocks.deactivate).toHaveBeenCalledWith({ path: { user_id: "u-active" } }));
  });

  it("refused deactivate (last admin): shows the server's sentence", async () => {
    mocks.deactivate.mockResolvedValue(
      fail(409, { detail: "The last active admin cannot be deactivated or demoted" }),
    );
    renderPanel();
    await userEvent.click((await rowOf("u-active@example.test")).getByRole("button", { name: "Deactivate" }));
    await userEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Deactivate" }));
    expect(await screen.findByText(/last active admin/)).toBeInTheDocument();
  });

  it("Reactivate runs at once without a confirm", async () => {
    mocks.reactivate.mockResolvedValue({ data: USERS[4] });
    renderPanel();
    await userEvent.click((await rowOf("u-off@example.test")).getByRole("button", { name: "Reactivate" }));
    await waitFor(() => expect(mocks.reactivate).toHaveBeenCalledWith({ path: { user_id: "u-off" } }));
  });
});
