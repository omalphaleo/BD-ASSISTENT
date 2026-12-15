/**
 * Component tests for the dashboard page (task M5-A10).
 *
 * Needed so each role sees the right heading and tiles from what the server returned, the tiles
 * lead to the detail screens, the reply note shows while replies are zero, and a failed load can
 * be retried. The generated API client is faked, so no request is sent. Figures are synthetic.
 */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import Dashboard from "@/components/dashboard/Dashboard";

const mocks = vi.hoisted(() => ({ dashboard: vi.fn(), sendingMode: vi.fn() }));

vi.mock("@/lib/dashboard/api", () => ({
  getDashboardNotificationsDashboardGet: mocks.dashboard,
}));
// The real sending setting; the banner must follow it and say nothing when it is unknown.
vi.mock("@/lib/outbox/api", () => ({
  getSendingModeComplianceSendingModeGet: mocks.sendingMode,
}));
// next/link needs the Next.js router at runtime; a plain anchor is enough to check the targets.
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const figures = (overrides: Record<string, unknown> = {}) => ({
  scope: "own",
  as_of: "2031-03-05T09:00:00Z",
  sent_today: 4,
  sent_last_7_days: 20,
  failed_sends: 2,
  leads_awaiting_review: 5,
  leads_needing_attention: 1,
  follow_ups_past_due: 3,
  // Reply figures (M6-B4); zero here so the existing badge assertions stay unambiguous.
  replies_awaiting_handling: 0,
  unclear_replies: 0,
  missed_reply_follow_ups: 0,
  replies: [
    { category: "interested", count: 0 },
    { category: "not_now", count: 0 },
  ],
  ...overrides,
});

beforeEach(() => {
  mocks.dashboard.mockReset();
  mocks.sendingMode.mockReset();
  mocks.sendingMode.mockResolvedValue({ data: { real_sending_enabled: true } });
});

describe("Dashboard", () => {
  it("shows the title, the rep subtitle and the last updated time", async () => {
    mocks.dashboard.mockResolvedValue({ data: figures() });
    render(<Dashboard />);

    expect(await screen.findByRole("heading", { name: "Dashboard", level: 1 })).toBeInTheDocument();
    expect(screen.getByText("Your activity across your campaigns")).toBeInTheDocument();
    expect(screen.getByText(/^Updated 5 Mar 2031, 2:30 PM IST$/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Refresh" })).toBeEnabled();
  });

  it("shows managers and admins the team subtitle", async () => {
    mocks.dashboard.mockResolvedValue({ data: figures({ scope: "team" }) });
    render(<Dashboard />);

    expect(await screen.findByText("Team activity across all campaigns")).toBeInTheDocument();
  });

  it("makes each whole card one link with label, number and description", async () => {
    mocks.dashboard.mockResolvedValue({ data: figures() });
    render(<Dashboard />);

    const failed = await screen.findByRole("link", { name: /Failed sends/ });
    expect(failed).toHaveAttribute("href", "/outbox?status=failed");
    expect(within(failed).getByText("2")).toBeInTheDocument();
    expect(within(failed).getByText("No retries left")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Leads to review/ })).toHaveAttribute("href", "/review");
    expect(screen.getByRole("link", { name: /Sent in last 7 days/ })).toHaveAttribute(
      "href",
      "/outbox?status=sent",
    );
    expect(screen.getByRole("link", { name: /Overdue follow-ups/ })).toHaveAttribute("href", "/outbox");
    expect(screen.getAllByRole("link")).toHaveLength(8);
  });

  it("shows the three reply tiles linking to the matching Replies views (M6-B7)", async () => {
    mocks.dashboard.mockResolvedValue({
      data: figures({ replies_awaiting_handling: 7, unclear_replies: 2, missed_reply_follow_ups: 1 }),
    });
    render(<Dashboard />);

    const toHandle = await screen.findByRole("link", { name: /Replies to handle/ });
    expect(toHandle).toHaveAttribute("href", "/replies?status=open");
    expect(within(toHandle).getByText("7")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Unclear replies/ })).toHaveAttribute(
      "href",
      "/replies?needs_label=1",
    );
    expect(screen.getByRole("link", { name: /Replies overdue/ })).toHaveAttribute(
      "href",
      "/replies?status=open",
    );
  });

  it("flags cards with text badges only when the count is above zero", async () => {
    mocks.dashboard.mockResolvedValue({ data: figures({ follow_ups_past_due: 0, failed_sends: 2 }) });
    render(<Dashboard />);

    expect(await screen.findByText("Needs review")).toBeInTheDocument();
    expect(screen.getByText("Needs attention")).toBeInTheDocument();
    expect(screen.queryByText("Overdue")).not.toBeInTheDocument();
  });

  it("with no replies hides the table and shows one empty state without internal wording", async () => {
    mocks.dashboard.mockResolvedValue({ data: figures() });
    render(<Dashboard />);

    expect(await screen.findByText("No replies yet")).toBeInTheDocument();
    expect(
      screen.getByText("Replies appear here when reply tracking is on."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.queryByText(/milestone|M6/i)).not.toBeInTheDocument();
  });

  it("with replies shows every category, counts right-aligned, and no empty state", async () => {
    mocks.dashboard.mockResolvedValue({
      data: figures({
        replies: [
          { category: "interested", count: 2 },
          { category: "not_now", count: 0 },
        ],
      }),
    });
    render(<Dashboard />);

    expect(await screen.findByRole("cell", { name: "Interested" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "Not now" })).toBeInTheDocument();
    expect(screen.queryByText("No replies yet")).not.toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Replies" }).className).toMatch(/alignRight/);
  });

  it("shows the test-mode banner only when the server says real sending is off", async () => {
    mocks.dashboard.mockResolvedValue({ data: figures() });
    mocks.sendingMode.mockResolvedValue({ data: { real_sending_enabled: false } });
    render(<Dashboard />);

    expect(await screen.findByText(/Test mode:/)).toBeInTheDocument();
  });

  it("shows no banner when real sending is on or the setting cannot be read", async () => {
    mocks.dashboard.mockResolvedValue({ data: figures() });
    mocks.sendingMode.mockRejectedValue(new Error("down"));
    render(<Dashboard />);

    await screen.findByRole("heading", { name: "Dashboard", level: 1 });
    expect(screen.queryByText(/Test mode:/)).not.toBeInTheDocument();
  });

  it("shows skeletons while loading, not zeros", () => {
    mocks.dashboard.mockReturnValue(new Promise(() => {}));
    render(<Dashboard />);

    expect(screen.getByText("Loading the dashboard…")).toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(screen.queryByText("0")).not.toBeInTheDocument();
  });

  it("Refresh disables the button with a spinner and keeps the old figures visible", async () => {
    mocks.dashboard.mockResolvedValueOnce({ data: figures() });
    let release: (value: unknown) => void = () => {};
    mocks.dashboard.mockReturnValueOnce(new Promise((resolve) => (release = resolve)));
    render(<Dashboard />);
    await screen.findByRole("heading", { name: "Dashboard", level: 1 });

    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));

    expect(screen.getByRole("button", { name: "Refresh" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Refresh" })).toHaveAttribute("aria-busy", "true");
    expect(screen.getByRole("link", { name: /Failed sends/ })).toBeInTheDocument();
    release({ data: figures({ failed_sends: 9 }) });
    expect(await within(await screen.findByRole("link", { name: /Failed sends/ })).findByText("9")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Refresh" })).toBeEnabled();
    expect(mocks.dashboard).toHaveBeenCalledTimes(2);
  });

  it("on failure shows the error with Retry and never zeros", async () => {
    mocks.dashboard.mockResolvedValueOnce({ response: { status: 500 } });
    mocks.dashboard.mockResolvedValueOnce({ data: figures() });
    render(<Dashboard />);

    expect(await screen.findByText("Couldn't load dashboard data")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(/something went wrong/i);
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByRole("link", { name: /Failed sends/ })).toBeInTheDocument();
  });
});
