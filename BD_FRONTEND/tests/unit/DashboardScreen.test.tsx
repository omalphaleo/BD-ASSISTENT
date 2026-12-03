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

const mocks = vi.hoisted(() => ({ dashboard: vi.fn() }));

vi.mock("@/lib/dashboard/api", () => ({
  getDashboardNotificationsDashboardGet: mocks.dashboard,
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
  replies: [
    { category: "interested", count: 0 },
    { category: "not_now", count: 0 },
  ],
  ...overrides,
});

beforeEach(() => {
  mocks.dashboard.mockReset();
});

describe("Dashboard", () => {
  it("shows a rep their own figures", async () => {
    mocks.dashboard.mockResolvedValue({ data: figures() });
    render(<Dashboard />);

    expect(await screen.findByRole("heading", { name: "Your activity" })).toBeInTheDocument();
    expect(screen.getByText("Figures for your own campaigns.", { exact: false })).toBeInTheDocument();
    const failed = screen.getByRole("link", { name: "Failed sends" }).closest("li") as HTMLElement;
    expect(within(failed).getByText("2")).toBeInTheDocument();
  });

  it("shows managers and admins the team totals", async () => {
    mocks.dashboard.mockResolvedValue({ data: figures({ scope: "team" }) });
    render(<Dashboard />);

    expect(await screen.findByRole("heading", { name: "Team activity" })).toBeInTheDocument();
    expect(screen.getByText("Totals across every campaign.", { exact: false })).toBeInTheDocument();
  });

  it("links the tiles to the detail screens", async () => {
    mocks.dashboard.mockResolvedValue({ data: figures() });
    render(<Dashboard />);

    expect(await screen.findByRole("link", { name: "Failed sends" })).toHaveAttribute(
      "href",
      "/outbox?status=failed",
    );
    expect(screen.getByRole("link", { name: "Leads awaiting review" })).toHaveAttribute(
      "href",
      "/review",
    );
  });

  it("explains that replies are empty until reply handling arrives", async () => {
    mocks.dashboard.mockResolvedValue({ data: figures() });
    render(<Dashboard />);

    expect(await screen.findByText(/No replies yet/)).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "Not now" })).toBeInTheDocument();
  });

  it("keeps the reply table inside the fixed-window scroller", async () => {
    // Dashboard results scroll below the fixed heading and activity tiles.
    mocks.dashboard.mockResolvedValue({ data: figures() });
    const { container } = render(<Dashboard />);
    await screen.findByRole("heading", { name: "Replies by category" });

    const scroller = container.querySelector(".fit-page > .fit-scroll");
    expect(scroller).toBeInTheDocument();
    expect(scroller?.querySelector(".data-table")).toBeInTheDocument();
  });

  it("hides the note and shows the counts when replies exist", async () => {
    mocks.dashboard.mockResolvedValue({
      data: figures({ replies: [{ category: "interested", count: 2 }] }),
    });
    render(<Dashboard />);

    expect(await screen.findByRole("cell", { name: "Interested" })).toBeInTheDocument();
    expect(screen.queryByText(/No replies yet/)).not.toBeInTheDocument();
  });

  it("reloads the figures when Refresh is pressed", async () => {
    mocks.dashboard.mockResolvedValue({ data: figures() });
    render(<Dashboard />);
    await screen.findByRole("heading", { name: "Your activity" });

    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));

    expect(mocks.dashboard).toHaveBeenCalledTimes(2);
  });

  it("shows a plain error with a retry when the load fails", async () => {
    mocks.dashboard.mockResolvedValueOnce({ response: { status: 500 } });
    mocks.dashboard.mockResolvedValueOnce({ data: figures() });
    render(<Dashboard />);

    expect(await screen.findByRole("alert")).toHaveTextContent(/something went wrong/i);
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));

    expect(await screen.findByRole("heading", { name: "Your activity" })).toBeInTheDocument();
  });
});
