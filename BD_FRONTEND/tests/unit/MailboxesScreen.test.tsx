/**
 * Component tests for the own-Mailboxes screen (task M7-B5).
 *
 * Needed so each status card, the connect redirect and return, the error states, the disconnect
 * confirmation and the Manager "not available" state cannot regress unnoticed. The generated API
 * client, the router and the signed-in user are faked, so no request is sent. All data is synthetic.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import MailboxesScreen from "@/components/mailboxes/MailboxesScreen";

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  connect: vi.fn(),
  disconnect: vi.fn(),
  makePrimary: vi.fn(),
  replace: vi.fn(),
  user: { id: "u1", role: "rep", email: "rep-one@example.test" } as {
    id: string;
    role: string;
    email: string;
  },
}));

vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: mocks.replace }) }));
vi.mock("@/lib/auth-context", () => ({ useCurrentUser: () => mocks.user }));
// Stands in for the generated client; each test sets what the server answers.
vi.mock("@/lib/mailboxes/api", () => ({
  listOwnConnectionsMailboxConnectionsGet: mocks.list,
  connectMailboxConnectionsConnectPost: mocks.connect,
  disconnectMailboxConnectionsMailboxIdDisconnectPost: mocks.disconnect,
  makePrimaryMailboxConnectionsMailboxIdMakePrimaryPost: mocks.makePrimary,
}));

const row = (overrides: Record<string, unknown> = {}) => ({
  mailbox_id: "m1",
  address: "rep@example.test",
  display_name: "Rep Example",
  is_active: true,
  connection_status: "not_connected",
  connected_at: null,
  status_note: null,
  needs_reconnect: false,
  is_primary: false,
  ...overrides,
});
const answer = (...items: Record<string, unknown>[]) => mocks.list.mockResolvedValue({ data: { items } });
const renderScreen = (connected = false, errorReason: string | null = null) =>
  render(<MailboxesScreen connected={connected} errorReason={errorReason} />);

const assign = vi.fn();
const realLocation = window.location;

beforeEach(() => {
  vi.clearAllMocks();
  mocks.user = { id: "u1", role: "rep", email: "rep-one@example.test" };
  // jsdom cannot navigate; a stub with `assign` records where the browser would go.
  Object.defineProperty(window, "location", { value: { ...realLocation, assign }, writable: true });
});
afterEach(() => {
  Object.defineProperty(window, "location", { value: realLocation, writable: true });
});

describe("status cards", () => {
  it("never connected (e.g. the login address): not listed, only the Connect button", async () => {
    answer(row());
    renderScreen();
    expect(await screen.findByText("No mailbox connected yet")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Connect Outlook/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Disconnect/ })).not.toBeInTheDocument();
  });

  it("pending: shows Pending Approval and Disconnect, no error", async () => {
    answer(row({ connection_status: "pending_approval", connected_at: "2031-03-05T09:00:00Z" }));
    renderScreen();
    expect(await screen.findByText("Pending Approval")).toBeInTheDocument();
    expect(screen.getByText(/Connected on/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Disconnect/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Reconnect Outlook/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("approved: Approved badge and Disconnect only", async () => {
    answer(row({ connection_status: "approved" }));
    renderScreen();
    expect(await screen.findByText("Approved")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Disconnect/ })).toBeInTheDocument();
    // "Connect Outlook" or "Reconnect Outlook"; a bare /Connect/i would also match "Disconnect".
    expect(screen.queryByRole("button", { name: /Reconnect Outlook/ })).not.toBeInTheDocument();
  });

  it("rejected: shows the admin note as plain text and a Reconnect button", async () => {
    answer(row({ connection_status: "rejected", status_note: "<b>Wrong</b> mailbox" }));
    renderScreen();
    expect(await screen.findByText("Rejected")).toBeInTheDocument();
    // The note is text, so the tag characters are shown rather than rendered.
    expect(screen.getByText(/<b>Wrong<\/b> mailbox/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Reconnect Outlook/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Disconnect/ })).toBeInTheDocument();
  });

  it("revoked: Revoked badge, note and Reconnect", async () => {
    answer(row({ connection_status: "revoked", status_note: "Left the team" }));
    renderScreen();
    expect(await screen.findByText("Revoked")).toBeInTheDocument();
    expect(screen.getByText(/Left the team/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Reconnect Outlook/ })).toBeInTheDocument();
  });

  it("needs reconnect: extra badge and a Reconnect button on an approved mailbox", async () => {
    answer(row({ connection_status: "approved", needs_reconnect: true }));
    renderScreen();
    expect(await screen.findByText("Needs reconnect")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Reconnect Outlook/ })).toBeInTheDocument();
  });

  it("inactive mailbox: says it was switched off by an admin", async () => {
    answer(row({ connection_status: "approved", is_active: false }));
    renderScreen();
    expect(await screen.findByText("Switched off by an admin")).toBeInTheDocument();
  });

  it("empty list: Connect Outlook in the empty state", async () => {
    answer();
    renderScreen();
    expect(await screen.findByText("No mailbox connected yet")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Connect Outlook Mailbox" })).toBeInTheDocument();
  });

  it("load failure: shows the error with Retry, and Retry loads again", async () => {
    mocks.list.mockResolvedValueOnce({ error: {}, response: { status: 500 } });
    renderScreen();
    expect(await screen.findByText("Something went wrong. Please try again.")).toBeInTheDocument();
    answer(row());
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("No mailbox connected yet")).toBeInTheDocument();
  });

  it("Refresh asks the server again", async () => {
    answer(row());
    renderScreen();
    await screen.findByText("No mailbox connected yet");
    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(mocks.list).toHaveBeenCalledTimes(2));
  });
});

describe("connect", () => {
  it("sends the browser to the https URL the server returned", async () => {
    answer(row());
    mocks.connect.mockResolvedValue({ data: { authorize_url: "https://login.example.test/authorize?x=1" } });
    renderScreen();
    await userEvent.click(await screen.findByRole("button", { name: /Connect Outlook/ }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith("https://login.example.test/authorize?x=1"));
  });

  it("refuses a non-https URL and shows an error instead of navigating", async () => {
    answer(row());
    mocks.connect.mockResolvedValue({ data: { authorize_url: "javascript:alert(1)" } });
    renderScreen();
    await userEvent.click(await screen.findByRole("button", { name: /Connect Outlook/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not connect");
    expect(assign).not.toHaveBeenCalled();
  });

  it("409 (mock mode) shows that Microsoft mail is not enabled", async () => {
    answer();
    mocks.connect.mockResolvedValue({ error: {}, response: { status: 409 } });
    renderScreen();
    await userEvent.click(await screen.findByRole("button", { name: "Connect Outlook Mailbox" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("not enabled in this environment");
  });

  it("503 shows that connections are unavailable; a thrown error shows the generic text", async () => {
    answer();
    mocks.connect.mockResolvedValueOnce({ error: {}, response: { status: 503 } });
    renderScreen();
    await userEvent.click(await screen.findByRole("button", { name: "Connect Outlook Mailbox" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("unavailable");
    mocks.connect.mockRejectedValueOnce(new Error("network"));
    await userEvent.click(screen.getByRole("button", { name: "Connect Outlook Mailbox" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Could not connect"));
  });
});

describe("return from Microsoft", () => {
  it("?connected=1: success banner and the address bar is cleaned", async () => {
    answer(row({ connection_status: "pending_approval" }));
    renderScreen(true, null);
    expect(await screen.findByRole("status")).toHaveTextContent("Outlook connected.");
    expect(mocks.replace).toHaveBeenCalledWith("/mailboxes");
  });

  it("?error=<reason>: the mapped message, never the raw reason", async () => {
    answer(row());
    renderScreen(false, "account_in_use");
    expect(await screen.findByRole("alert")).toHaveTextContent("already linked to another user");
    expect(screen.queryByText(/account_in_use/)).not.toBeInTheDocument();
    expect(mocks.replace).toHaveBeenCalledWith("/mailboxes");
  });

  it("an unknown reason gets the generic message", async () => {
    answer(row());
    renderScreen(false, "<script>x</script>");
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not connect the mailbox");
    expect(screen.queryByText(/script/)).not.toBeInTheDocument();
  });

  it("a plain visit shows no banner and does not touch the address", async () => {
    answer(row());
    renderScreen();
    await screen.findByText("No mailbox connected yet");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(mocks.replace).not.toHaveBeenCalled();
  });
});

describe("disconnect", () => {
  it("asks first; Cancel sends nothing", async () => {
    answer(row({ connection_status: "approved" }));
    renderScreen();
    await userEvent.click(await screen.findByRole("button", { name: /Disconnect/ }));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("Disconnect rep@example.test?");
    expect(dialog).toHaveTextContent("approve the mailbox again");
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(mocks.disconnect).not.toHaveBeenCalled();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it("Confirm sends the request and shows the mailbox as not connected", async () => {
    answer(row({ connection_status: "approved" }));
    mocks.disconnect.mockResolvedValue({ data: row({ connection_status: "not_connected" }) });
    renderScreen();
    await userEvent.click(await screen.findByRole("button", { name: /Disconnect/ }));
    await userEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Disconnect" }));
    expect(mocks.disconnect).toHaveBeenCalledWith({ path: { mailbox_id: "m1" } });
    expect(await screen.findByText("No mailbox connected yet")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("was disconnected");
  });

  it("an admin does not see the re-approval sentence", async () => {
    mocks.user = { id: "u2", role: "admin", email: "admin-two@example.test" };
    answer(row({ connection_status: "approved" }));
    renderScreen();
    await userEvent.click(await screen.findByRole("button", { name: /Disconnect/ }));
    expect(await screen.findByRole("alertdialog")).not.toHaveTextContent("approve the mailbox again");
  });

  it("a 404 from the server shows an error and keeps the card", async () => {
    answer(row({ connection_status: "approved" }));
    mocks.disconnect.mockResolvedValue({ error: {}, response: { status: 404 } });
    renderScreen();
    await userEvent.click(await screen.findByRole("button", { name: /Disconnect/ }));
    await userEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Disconnect" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("no longer exists");
    expect(screen.getByText("Approved")).toBeInTheDocument();
  });
});

describe("primary mailbox", () => {
  const two = () => [
    row({ mailbox_id: "m1", address: "one@example.test", connection_status: "approved", is_primary: true }),
    row({ mailbox_id: "m2", address: "two@example.test", connection_status: "approved" }),
  ];

  it("with two connected mailboxes only the non-primary one offers Make primary, and the primary shows a badge", async () => {
    answer(...two());
    renderScreen();
    expect(await screen.findByText("Primary")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /Make primary/ })).toHaveLength(1);
    expect(screen.getByRole("button", { name: /Make primary\s*two@example.test/ })).toBeInTheDocument();
  });

  it("a single connected mailbox offers no choice", async () => {
    answer(row({ connection_status: "approved" }));
    renderScreen();
    await screen.findByText("Approved");
    expect(screen.queryByRole("button", { name: /Make primary/ })).not.toBeInTheDocument();
  });

  it("Make primary calls the server, says so and reloads the list", async () => {
    answer(...two());
    mocks.makePrimary.mockResolvedValue({ data: row({ mailbox_id: "m2", is_primary: true }) });
    renderScreen();
    await userEvent.click(await screen.findByRole("button", { name: /Make primary\s*two@example.test/ }));
    expect(mocks.makePrimary).toHaveBeenCalledWith({ path: { mailbox_id: "m2" } });
    expect(await screen.findByRole("status")).toHaveTextContent("two@example.test is now your primary mailbox");
    await waitFor(() => expect(mocks.list).toHaveBeenCalledTimes(2));
  });

  it("a server refusal shows an error and no success message", async () => {
    answer(...two());
    mocks.makePrimary.mockResolvedValue({ error: {}, response: { status: 409 } });
    renderScreen();
    await userEvent.click(await screen.findByRole("button", { name: /Make primary\s*two@example.test/ }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });
});

describe("roles", () => {
  it("a manager sees the not-available state and no request is sent (M7-D14)", () => {
    mocks.user = { id: "u3", role: "manager", email: "mgr-three@example.test" };
    renderScreen();
    expect(screen.getByText("Not available for your role")).toBeInTheDocument();
    expect(mocks.list).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: /Connect/ })).not.toBeInTheDocument();
  });
});
