/**
 * Component tests for the campaign list screen (task M4-B2).
 *
 * Needed so the table, the empty state and the failure message cannot regress unnoticed, and (T-536)
 * so the status tabs with counts, search, sort, the status badge icon, the Edit/View/Review action,
 * the "..." menu, the paging and the identical layout for a rep and an admin stay as designed. The
 * generated API client is faked, so no request is sent, and every row below is synthetic.
 */
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import CampaignList from "@/components/campaigns/CampaignList";

const mocks = vi.hoisted(() => ({ list: vi.fn(), role: { current: "rep" } }));

vi.mock("@/lib/campaigns/api", () => ({ listCampaignsCampaignsGet: mocks.list }));
// The signed-in person: id u1 owns the sample campaign, so a draft of theirs gets "Edit", not "View".
vi.mock("@/lib/auth-context", () => ({
  useCurrentUser: () => ({ id: "u1", role: mocks.role.current }),
}));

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

  it("the list has no section tabs: Contacts, Emails and Activity moved into the campaign detail page (T-236)", async () => {
    mocks.list.mockResolvedValue({ data: { items: [campaign] } });
    render(<CampaignList />);
    await screen.findByRole("link", { name: "Q1 push" });

    expect(screen.queryByRole("navigation", { name: "Campaign sections" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Activity" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Contacts" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Emails" })).not.toBeInTheDocument();
  });

  it("status buttons: All campaigns first with label and count pill, a status button filters the table", async () => {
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
    expect(chips[0]).toHaveTextContent("All campaigns3");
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

  /** The campaign names in the table, in display order. */
  function tableNames(): string[] {
    return within(screen.getByRole("table"))
      .getAllByRole("row")
      .slice(1)
      .map((tableRow) => within(tableRow).getAllByRole("cell")[0].textContent ?? "");
  }

  it("T-536: the status badge has an icon and there is no Clicked column (the list has no such data)", async () => {
    mocks.list.mockResolvedValue({ data: { items: [campaign] } });
    render(<CampaignList />);
    await screen.findByRole("link", { name: "Q1 push" });

    const badge = within(screen.getByRole("table")).getByText("In review");
    expect(badge.querySelector("svg")).not.toBeNull();
    const headers = screen.getAllByRole("columnheader").map((header) => header.textContent);
    expect(headers).toEqual([
      "Name",
      "Status",
      "Owner",
      "Mailbox",
      "Eligible / selected",
      "Excluded",
      "Target date (planned)",
      "Created",
      "Action",
    ]);
    expect(screen.queryByRole("columnheader", { name: "Clicked" })).not.toBeInTheDocument();
  });

  it("T-536: the New campaign button has a plus icon", async () => {
    mocks.list.mockResolvedValue({ data: { items: [campaign] } });
    render(<CampaignList />);

    const button = await screen.findByRole("link", { name: "New campaign" });
    expect(button.querySelector("svg")).not.toBeNull();
  });

  it("T-536: a draft you own has Edit, someone else's draft View, any later campaign Review", async () => {
    mocks.role.current = "admin";
    mocks.list.mockResolvedValue({
      data: {
        items: [
          campaign,
          { ...campaign, id: "c2", name: "Mine draft", status: "draft" },
          { ...campaign, id: "c3", name: "Theirs draft", status: "draft", owner: { id: "u9", email: "other@example.com" } },
        ],
      },
    });
    render(<CampaignList />);
    await screen.findByRole("link", { name: "Q1 push" });

    expect(screen.getByRole("link", { name: "Review Q1 push" })).toHaveAttribute("href", "/review?campaign=c1");
    expect(screen.getByRole("link", { name: "Edit Mine draft" })).toHaveAttribute("href", "/campaigns/c2");
    expect(screen.getByRole("link", { name: "View Theirs draft" })).toHaveAttribute("href", "/campaigns/c3");
  });

  it("T-536: the ... menu holds only links to existing pages, depending on the status", async () => {
    const user = userEvent.setup();
    mocks.list.mockResolvedValue({
      data: {
        items: [
          campaign,
          { ...campaign, id: "c2", name: "Live one", status: "running" },
          { ...campaign, id: "c3", name: "Fresh draft", status: "draft" },
        ],
      },
    });
    render(<CampaignList />);
    await screen.findByRole("link", { name: "Q1 push" });
    const items = () => screen.getAllByRole("menuitem").map((item) => [item.textContent, item.getAttribute("href")]);

    await user.click(screen.getByRole("button", { name: "More actions for Q1 push" }));
    expect(items()).toEqual([
      ["Open campaign", "/campaigns/c1"],
      ["Review emails", "/review?campaign=c1"],
    ]);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "More actions for Live one" }));
    expect(items()).toEqual([
      ["Open campaign", "/campaigns/c2"],
      ["Review emails", "/review?campaign=c2"],
      ["Open execution monitor", "/campaigns/c2/monitor"],
    ]);
    await user.click(screen.getByRole("button", { name: "More actions for Fresh draft" }));
    expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Open campaign"]);
  });

  it("T-536: Sort by defaults to Recent and also orders by name, oldest, most leads and target date", async () => {
    const user = userEvent.setup();
    mocks.list.mockResolvedValue({
      data: {
        items: [
          { ...campaign, id: "c1", name: "Bravo", created_at: "2026-11-01T10:00:00Z", lead_count: 5, target_completion_date: null },
          { ...campaign, id: "c2", name: "Alpha", created_at: "2026-11-20T10:00:00Z", lead_count: 50, target_completion_date: "2026-12-20" },
          { ...campaign, id: "c3", name: "Charlie", created_at: "2026-11-10T10:00:00Z", lead_count: 20, target_completion_date: "2026-12-05" },
        ],
      },
    });
    render(<CampaignList />);
    await screen.findByRole("link", { name: "Bravo" });
    const sort = screen.getByRole("combobox", { name: "Sort by" });

    expect(sort).toHaveValue("recent");
    expect(tableNames()).toEqual(["Alpha", "Charlie", "Bravo"]);
    await user.selectOptions(sort, "oldest");
    expect(tableNames()).toEqual(["Bravo", "Charlie", "Alpha"]);
    await user.selectOptions(sort, "name");
    expect(tableNames()).toEqual(["Alpha", "Bravo", "Charlie"]);
    await user.selectOptions(sort, "leads");
    expect(tableNames()).toEqual(["Alpha", "Charlie", "Bravo"]);
    await user.selectOptions(sort, "target");
    expect(tableNames()).toEqual(["Charlie", "Alpha", "Bravo"]); // no target date goes last
  });

  it("T-536: pages 18 campaigns at a time with the numbered pager and 'Showing a-b of n campaigns'", async () => {
    const user = userEvent.setup();
    const items = Array.from({ length: 20 }, (_, index) => ({
      ...campaign,
      id: `k${index}`,
      name: `Campaign ${String(index).padStart(2, "0")}`,
      created_at: `2026-11-${String(index + 1).padStart(2, "0")}T10:00:00Z`,
    }));
    mocks.list.mockResolvedValue({ data: { items } });
    render(<CampaignList />);
    await screen.findByRole("link", { name: "Campaign 19" });

    expect(tableNames()).toHaveLength(18);
    expect(screen.getByText(/Showing 1–18 of 20 campaigns/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Page 2" }));

    expect(tableNames()).toEqual(["Campaign 01", "Campaign 00"]);
    expect(screen.getByText(/Showing 19–20 of 20 campaigns/)).toBeInTheDocument();
  });

  it("T-536: a rep and an admin see the same layout, each with the campaigns the server returned", async () => {
    const own = { ...campaign, name: "Own" };
    const rows: Record<string, string[]> = {};
    for (const [role, items] of [
      ["rep", [own]],
      ["admin", [own, { ...campaign, id: "c2", name: "Rep two's", owner: { id: "u2", email: "rep2@example.com" } }]],
    ] as const) {
      mocks.role.current = role;
      mocks.list.mockResolvedValue({ data: { items } });
      const { unmount } = render(<CampaignList />);
      await screen.findByRole("link", { name: "Own" });
      rows[role] = screen.getAllByRole("columnheader").map((header) => header.textContent ?? "");
      expect(screen.getByRole("group", { name: "Filter by campaign status" })).toBeInTheDocument();
      expect(screen.getByRole("combobox", { name: "Sort by" })).toBeInTheDocument();
      expect(screen.getByRole("textbox", { name: "Search campaigns" })).toBeInTheDocument();
      expect(screen.getAllByRole("link", { name: /^Review / })).toHaveLength(items.length);
      unmount();
    }
    expect(rows.admin).toEqual(rows.rep);
  });
});
