/**
 * Component tests for the campaign list screen (task M4-B2).
 *
 * Needed so the table, the empty state and the failure message cannot regress unnoticed. The
 * generated API client is faked, so no request is sent, and every row below is synthetic.
 */
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import CampaignList from "@/components/campaigns/CampaignList";

const mocks = vi.hoisted(() => ({ list: vi.fn(), role: { current: "rep" } }));

vi.mock("@/lib/campaigns/api", () => ({ listCampaignsCampaignsGet: mocks.list }));
vi.mock("@/lib/auth-context", () => ({ useCurrentUser: () => ({ role: mocks.role.current }) }));

const campaign = {
  id: "c1",
  name: "Q1 push",
  status: "awaiting_review",
  owner: { id: "u1", email: "rep1@example.com" },
  mailbox_id: null,
  sequence_config: { follow_up_1_business_day: 3, follow_up_2_business_day: 7 },
  target_completion_date: "2026-12-15",
  lead_count: 40,
  eligible_count: 31,
  excluded_count: 9,
  exclusions: [{ reason: "opted_out", count: 9 }],
  created_at: "2026-11-29T10:00:00Z",
  updated_at: "2026-11-29T10:00:00Z",
};

describe("CampaignList", () => {
  beforeEach(() => {
    mocks.list.mockReset();
    mocks.role.current = "rep";
  });

  it("shows each campaign with its status, owner and counts and links to it", async () => {
    mocks.list.mockResolvedValue({ data: { items: [campaign] } });
    render(<CampaignList />);

    const link = await screen.findByRole("link", { name: "Q1 push" });
    expect(link).toHaveAttribute("href", "/campaigns/c1");
    expect(within(screen.getByRole("table")).getByText("In review")).toHaveClass("badge-warn");
    expect(screen.getByText("rep1@example.com")).toBeInTheDocument();
    expect(screen.getByText("31 / 40")).toBeInTheDocument();
    expect(screen.getByText("15 Dec 2026")).toBeInTheDocument();
  });

  it("shows the sender mailbox after the owner, with the display name on hover, or a dash (T-245)", async () => {
    mocks.list.mockResolvedValue({
      data: {
        items: [
          {
            ...campaign,
            id: "c2",
            name: "With mailbox",
            mailbox_id: "m1",
            mailbox_email: "sales@alphaleo.example",
            mailbox_display_name: "Sales team",
          },
          { ...campaign, id: "c3", name: "No mailbox" },
        ],
      },
    });
    render(<CampaignList />);

    await screen.findByRole("link", { name: "With mailbox" });
    const headers = screen.getAllByRole("columnheader").map((header) => header.textContent);
    expect(headers.indexOf("Mailbox")).toBe(headers.indexOf("Owner") + 1);
    expect(screen.getByText("sales@alphaleo.example")).toHaveAttribute("title", "Sales team");
    // No mailbox chosen: a dash, and no tooltip.
    expect(screen.getByText("—")).not.toHaveAttribute("title");
  });

  it("hides the New campaign link for an admin and a manager (only reps create)", async () => {
    for (const role of ["admin", "manager"]) {
      mocks.role.current = role;
      mocks.list.mockResolvedValue({ data: { items: [campaign] } });
      const { unmount } = render(<CampaignList />);
      await screen.findByRole("link", { name: "Q1 push" });
      expect(screen.queryByRole("link", { name: "New campaign" })).not.toBeInTheDocument();
      unmount();
    }
  });

  it("always offers the New campaign link (the server decides who may create)", async () => {
    mocks.list.mockResolvedValue({ data: { items: [] } });
    render(<CampaignList />);

    expect(await screen.findByText("No campaigns yet.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "New campaign" })).toHaveAttribute(
      "href",
      "/campaigns/new",
    );
  });

  it("shows a fixed failure message when the list cannot be loaded", async () => {
    mocks.list.mockResolvedValue({ data: undefined, response: { status: 500 }, error: { detail: "boom" } });
    render(<CampaignList />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong");
    expect(screen.queryByText(/boom/)).not.toBeInTheDocument();
  });

  it("admin: a campaign with a waiting lead shows Waiting for approval on an amber row with a legend; others do not", async () => {
    mocks.role.current = "admin";
    const waiting = { ...campaign, id: "c2", name: "Asking push", status: "waiting_for_approval" };
    mocks.list.mockResolvedValue({ data: { items: [campaign, waiting] } });
    render(<CampaignList />);

    const badge = await within(await screen.findByRole("table")).findByText("Waiting for approval");
    expect(badge).toHaveClass("badge-warn");
    expect(badge.closest("tr")).toHaveClass("campaign-row-awaiting-approval");
    expect(screen.getByRole("link", { name: "Q1 push" }).closest("tr")).not.toHaveClass(
      "campaign-row-awaiting-approval",
    );
    expect(screen.queryByRole("columnheader", { name: "Approval" })).not.toBeInTheDocument();
    // The tint states its meaning in words, and it is the colour family of the badge (warning).
    expect(screen.getByText("Highlighted rows have leads waiting for your approval.")).toBeInTheDocument();
  });

  it("a rep sees the Waiting for approval status but no highlighted row or legend", async () => {
    mocks.list.mockResolvedValue({
      data: { items: [{ ...campaign, status: "waiting_for_approval" }] },
    });
    render(<CampaignList />);

    const badge = await within(await screen.findByRole("table")).findByText("Waiting for approval");
    expect(badge.closest("tr")).not.toHaveClass("campaign-row-awaiting-approval");
    expect(screen.queryByText(/Highlighted rows/)).not.toBeInTheDocument();
  });

  it("admin: the list reloads every 20 seconds and when the tab gets focus", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      mocks.role.current = "admin";
      mocks.list.mockResolvedValue({ data: { items: [campaign] } });
      render(<CampaignList />);
      await screen.findByRole("link", { name: "Q1 push" });
      expect(mocks.list).toHaveBeenCalledTimes(1);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(20_000);
      });
      expect(mocks.list).toHaveBeenCalledTimes(2);

      await act(async () => {
        window.dispatchEvent(new Event("focus"));
      });
      expect(mocks.list).toHaveBeenCalledTimes(3);
    } finally {
      vi.useRealTimers();
    }
  });

  it("section tabs: Campaigns is selected, Contacts and Emails link to existing pages, no Reports or Settings", async () => {
    mocks.list.mockResolvedValue({ data: { items: [campaign] } });
    render(<CampaignList />);
    await screen.findByRole("link", { name: "Q1 push" });

    const nav = screen.getByRole("navigation", { name: "Campaign sections" });
    expect(within(nav).getByRole("button", { name: "Campaigns" })).toHaveAttribute("aria-current", "page");
    expect(within(nav).getByRole("link", { name: "Contacts" })).toHaveAttribute("href", "/leads");
    expect(within(nav).getByRole("link", { name: "Emails" })).toHaveAttribute("href", "/outbox");
    expect(within(nav).queryByText("Reports")).not.toBeInTheDocument();
    expect(within(nav).queryByText("Settings")).not.toBeInTheDocument();
  });

  it("Activity tab lists the same campaigns newest first with a Monitor link for sending ones", async () => {
    mocks.list.mockResolvedValue({
      data: {
        items: [
          campaign,
          { ...campaign, id: "c9", name: "Live push", status: "running", created_at: "2026-12-01T10:00:00Z" },
        ],
      },
    });
    render(<CampaignList />);
    await screen.findByRole("link", { name: "Q1 push" });
    await userEvent.click(screen.getByRole("button", { name: "Activity" }));

    const body = within(screen.getByRole("table")).getAllByRole("row").slice(1);
    expect(within(body[0]).getByRole("link", { name: "Live push" })).toBeInTheDocument();
    expect(within(body[0]).getByRole("link", { name: "Monitor" })).toHaveAttribute("href", "/campaigns/c9/monitor");
    expect(within(body[1]).queryByRole("link", { name: "Monitor" })).not.toBeInTheDocument();
  });

  it("status strip: All campaigns first with counts, a status chip filters the table", async () => {
    mocks.list.mockResolvedValue({
      data: {
        items: [
          campaign,
          { ...campaign, id: "c2", name: "Live one", status: "running" },
          { ...campaign, id: "c3", name: "Live two", status: "running" },
        ],
      },
    });
    render(<CampaignList />);
    await screen.findByRole("link", { name: "Q1 push" });

    const strip = screen.getByRole("group", { name: "Filter by campaign status" });
    const chips = within(strip).getAllByRole("button");
    expect(chips[0]).toHaveTextContent("3All campaigns");
    expect(within(strip).getByRole("button", { name: /Running/ })).toHaveTextContent("2");
    // Contact-engagement names are not campaign statuses, so they are not offered.
    expect(within(strip).queryByText("Cold")).not.toBeInTheDocument();

    await userEvent.click(within(strip).getByRole("button", { name: /Running/ }));
    expect(screen.queryByRole("link", { name: "Q1 push" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Live one" })).toBeInTheDocument();

    await userEvent.click(chips[0]);
    expect(screen.getByRole("link", { name: "Q1 push" })).toBeInTheDocument();
  });

  it("search narrows by name, owner or mailbox and shows a clear message with Clear filters when nothing matches", async () => {
    mocks.list.mockResolvedValue({
      data: { items: [campaign, { ...campaign, id: "c2", name: "Other", owner: { id: "u2", email: "rep2@example.com" } }] },
    });
    render(<CampaignList />);
    await screen.findByRole("link", { name: "Q1 push" });

    await userEvent.type(screen.getByRole("textbox", { name: "Search campaigns" }), "rep2");
    expect(screen.queryByRole("link", { name: "Q1 push" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Other" })).toBeInTheDocument();

    await userEvent.clear(screen.getByRole("textbox", { name: "Search campaigns" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Search campaigns" }), "zzz");
    expect(screen.getByText("No campaigns match.")).toBeInTheDocument();
    await userEvent.click(screen.getAllByRole("button", { name: "Clear filters" })[0]);
    expect(screen.getByRole("link", { name: "Q1 push" })).toBeInTheDocument();
  });
});
