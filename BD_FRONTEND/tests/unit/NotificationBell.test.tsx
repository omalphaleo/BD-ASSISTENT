/**
 * Component tests for the header notification bell (task M5-A10).
 *
 * Needed so the unread badge, the dropdown list, "mark read on click then follow the link" and
 * "mark all as read" keep working, and so a failed load or action never blocks the shell. The
 * generated API client and the router are faked, so no request is sent. Alerts are synthetic.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import NotificationBell from "@/components/notifications/NotificationBell";

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  markOne: vi.fn(),
  markAll: vi.fn(),
  push: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/leads",
  useRouter: () => ({ push: mocks.push }),
}));
vi.mock("@/lib/dashboard/api", () => ({
  listNotificationsNotificationsGet: mocks.list,
  markNotificationReadNotificationsNotificationIdReadPost: mocks.markOne,
  markAllReadNotificationsReadAllPost: mocks.markAll,
}));

const alert = (overrides: Record<string, unknown>) => ({
  id: "n1",
  type: "failed_send",
  title: "An email could not be sent in campaign Q1 push",
  link: "/outbox",
  created_at: "2031-03-05T09:00:00Z",
  read_at: null,
  ...overrides,
});

beforeEach(() => {
  mocks.list.mockReset();
  mocks.markOne.mockReset();
  mocks.markAll.mockReset();
  mocks.push.mockReset();
});

describe("NotificationBell", () => {
  it("shows the unread count on the badge and in the accessible name", async () => {
    mocks.list.mockResolvedValue({ data: { items: [alert({})], unread_count: 3 } });
    render(<NotificationBell />);

    expect(await screen.findByRole("button", { name: "Notifications, 3 unread" })).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
  });

  it("shows a plain bell with no badge when nothing is unread", async () => {
    mocks.list.mockResolvedValue({ data: { items: [], unread_count: 0 } });
    render(<NotificationBell />);

    expect(await screen.findByRole("button", { name: "Notifications" })).toBeInTheDocument();
  });

  it("stays a plain bell when the load fails", async () => {
    mocks.list.mockResolvedValue({ response: { status: 500 } });
    render(<NotificationBell />);

    expect(await screen.findByRole("button", { name: "Notifications" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("reloads and lists the alerts when opened", async () => {
    mocks.list.mockResolvedValue({ data: { items: [alert({})], unread_count: 1 } });
    render(<NotificationBell />);
    await userEvent.click(await screen.findByRole("button", { name: /Notifications/ }));

    expect(await screen.findByText(/could not be sent in campaign Q1 push/)).toBeInTheDocument();
    expect(mocks.list.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it("shows an empty message when there are no alerts", async () => {
    mocks.list.mockResolvedValue({ data: { items: [], unread_count: 0 } });
    render(<NotificationBell />);
    await userEvent.click(await screen.findByRole("button", { name: "Notifications" }));

    expect(await screen.findByText("No notifications.")).toBeInTheDocument();
  });

  it("marks an unread alert read and follows its link", async () => {
    mocks.list.mockResolvedValue({ data: { items: [alert({})], unread_count: 1 } });
    mocks.markOne.mockResolvedValue({ data: alert({ read_at: "2031-03-05T09:05:00Z" }) });
    render(<NotificationBell />);
    await userEvent.click(await screen.findByRole("button", { name: /Notifications/ }));

    await userEvent.click(await screen.findByRole("button", { name: /could not be sent/ }));

    await waitFor(() => expect(mocks.push).toHaveBeenCalledWith("/outbox"));
    expect(mocks.markOne).toHaveBeenCalledWith({ path: { notification_id: "n1" } });
  });

  it("opens the reply for a reply alert: marks it read and goes to /replies/<id> (M6-B7)", async () => {
    const reply = alert({
      id: "n9",
      type: "new_reply",
      title: "New reply in campaign Q1 push: Interested",
      link: "/replies/r1",
    });
    mocks.list.mockResolvedValue({ data: { items: [reply], unread_count: 1 } });
    mocks.markOne.mockResolvedValue({ data: { ...reply, read_at: "2031-03-05T09:05:00Z" } });
    render(<NotificationBell />);
    await userEvent.click(await screen.findByRole("button", { name: /Notifications/ }));

    await userEvent.click(await screen.findByRole("button", { name: /New reply in campaign/ }));

    await waitFor(() => expect(mocks.push).toHaveBeenCalledWith("/replies/r1"));
    expect(mocks.markOne).toHaveBeenCalledWith({ path: { notification_id: "n9" } });
  });

  it("does not mark an already read alert again but still follows its link", async () => {
    mocks.list.mockResolvedValue({
      data: { items: [alert({ read_at: "2031-03-05T09:01:00Z" })], unread_count: 0 },
    });
    render(<NotificationBell />);
    await userEvent.click(await screen.findByRole("button", { name: "Notifications" }));

    await userEvent.click(await screen.findByRole("button", { name: /could not be sent/ }));

    await waitFor(() => expect(mocks.push).toHaveBeenCalledWith("/outbox"));
    expect(mocks.markOne).not.toHaveBeenCalled();
  });

  it("stays on the page and says so when marking read fails", async () => {
    mocks.list.mockResolvedValue({ data: { items: [alert({})], unread_count: 1 } });
    mocks.markOne.mockResolvedValue({ response: { status: 500 } });
    render(<NotificationBell />);
    await userEvent.click(await screen.findByRole("button", { name: /Notifications/ }));

    await userEvent.click(await screen.findByRole("button", { name: /could not be sent/ }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/could not mark this alert/i);
    expect(mocks.push).not.toHaveBeenCalled();
  });

  it("marks all alerts read and reloads the list", async () => {
    mocks.list.mockResolvedValue({ data: { items: [alert({})], unread_count: 2 } });
    mocks.markAll.mockResolvedValue({ data: { updated: 2 } });
    render(<NotificationBell />);
    await userEvent.click(await screen.findByRole("button", { name: /Notifications/ }));
    const before = mocks.list.mock.calls.length;

    await userEvent.click(await screen.findByRole("button", { name: "Mark all as read" }));

    await waitFor(() => expect(mocks.list.mock.calls.length).toBeGreaterThan(before));
    expect(mocks.markAll).toHaveBeenCalledTimes(1);
  });

  it("closes the dropdown on Escape", async () => {
    mocks.list.mockResolvedValue({ data: { items: [], unread_count: 0 } });
    render(<NotificationBell />);
    await userEvent.click(await screen.findByRole("button", { name: "Notifications" }));
    expect(await screen.findByText("No notifications.")).toBeInTheDocument();

    await userEvent.keyboard("{Escape}");

    expect(screen.queryByText("No notifications.")).not.toBeInTheDocument();
  });
});
