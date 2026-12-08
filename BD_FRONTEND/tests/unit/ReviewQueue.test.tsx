/**
 * Component tests for the review queue (task M4-B5).
 *
 * Needed so the grouping, the rule that only clean Ready rows can be ticked, the "see the list
 * first" confirmation before a bulk approval, the display of what the server left out and the
 * read-only view for managers cannot regress unnoticed. The generated client and the signed-in
 * user are faked, so no request is sent; every row is synthetic.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ReviewQueue from "@/components/review/ReviewQueue";

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  bulk: vi.fn(),
  role: { current: "rep" },
}));

vi.mock("@/lib/review/api", () => ({
  listSequencesSequencesGet: mocks.list,
  bulkApproveSequencesBulkApprovePost: mocks.bulk,
}));
vi.mock("@/lib/auth-context", () => ({ useCurrentUser: () => ({ role: mocks.role.current }) }));

function row(id: string, name: string, overrides: Record<string, unknown> = {}) {
  return {
    id,
    campaign_id: "c1",
    campaign_name: "Q1 push",
    status: "ready",
    lead_name: name,
    lead_id: "person-1",
    lead_title: "CTO",
    company_name: `${name} Corp`,
    warning_count: 0,
    failure_count: 0,
    drafts_approved: true,
    updated_at: "2026-11-30T10:00:00Z",
    ...overrides,
  };
}

const ROWS = [
  row("s1", "Ada Clean"),
  row("s2", "Bob Warned", { warning_count: 2 }),
  row("s3", "Cy Failed", { status: "needs_attention", failure_count: 1 }),
  row("s4", "Di Done", { status: "approved" }),
];

describe("ReviewQueue", () => {
  beforeEach(() => {
    Object.values(mocks).forEach((mock) => "mockReset" in mock && mock.mockReset());
    mocks.role.current = "rep";
    mocks.list.mockResolvedValue({ data: { items: ROWS, total: ROWS.length } });
  });

  it("groups sequences by status and links each to its page", async () => {
    render(<ReviewQueue />);

    expect(await screen.findByRole("heading", { name: "Ready (2)" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Needs attention (1)" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Approved (1)" })).toBeInTheDocument();
    const ready = screen.getByRole("region", { name: "Ready" });
    expect(within(ready).getAllByRole("link", { name: "Open" })[0]).toHaveAttribute("href", "/review/s1");
    expect(screen.getByText("2 warnings")).toBeInTheDocument();
    expect(screen.getByText("1 failed")).toBeInTheDocument();
  });

  it("uses the same page shell as /campaigns: ui-page, a card header, card campaigns (T-276)", async () => {
    // Same container, header card and table classes as the Campaigns page, so switching feels seamless.
    const { container } = render(<ReviewQueue />);
    await screen.findByRole("heading", { name: "Ready (2)" });

    const page = container.querySelector(".ui-page.review-queue-page");
    expect(page).toBeInTheDocument();
    expect(page).not.toHaveClass("fit-page"); // scrolls in the shared centred area, no own scroller
    const header = page?.querySelector("header.card.ui-page-header");
    expect(header?.querySelector("h1.ui-page-title")).toHaveTextContent("Review");
    expect(header?.querySelector("p.ui-page-subtitle")).toHaveTextContent("4 sequences");
    expect(page?.querySelector("section.card.review-campaign")).toBeInTheDocument();
    expect(page?.querySelectorAll("table.data-table.ui-data-table")).toHaveLength(3);
  });

  it("colours the count pills like the Campaigns badges, and greys a zero count (T-276)", async () => {
    render(<ReviewQueue />);
    const toggle = await screen.findByRole("button", { name: /Q1 push/ });

    // ROWS: 2 Ready, 1 Needs attention, 1 Approved, 0 Cancelled.
    expect(within(toggle).getByText("2 Ready")).toHaveClass("badge-warn");
    expect(within(toggle).getByText("1 Approved")).toHaveClass("badge-ok");
    expect(within(toggle).getByText("1 Needs attention")).toHaveClass("badge-danger");
    const zero = within(toggle).getByText("0 Cancelled");
    expect(zero).toHaveClass("badge");
    expect(zero).not.toHaveClass("badge-danger");
  });

  describe("campaign accordions (T-275)", () => {
    const TWO_CAMPAIGNS = [
      row("a1", "Ada Clean", { campaign_id: "c2", campaign_name: "Beta push" }),
      row("a2", "Al Approved", { campaign_id: "c2", campaign_name: "Beta push", status: "approved" }),
      row("a3", "Amy Cancelled", { campaign_id: "c2", campaign_name: "Beta push", status: "rejected" }),
      row("z1", "Zed Done", { campaign_id: "c1", campaign_name: "Alpha push", status: "approved" }),
      row("z2", "Zoe Clean", { campaign_id: "c3", campaign_name: "Gamma push" }),
    ];

    beforeEach(() => {
      mocks.list.mockResolvedValue({ data: { items: TWO_CAMPAIGNS, total: TWO_CAMPAIGNS.length } });
    });

    it("lists one collapsible card per campaign, those with Ready sequences first and open", async () => {
      render(<ReviewQueue />);
      await screen.findByRole("button", { name: /Beta push/ });

      const buttons = screen.getAllByRole("button", { name: /push/ }).filter((b) => b.hasAttribute("aria-expanded"));
      // Beta and Gamma have Ready rows (sorted by name), Alpha has none so it comes last.
      expect(buttons.map((b) => b.textContent)).toEqual([
        expect.stringContaining("Beta push"),
        expect.stringContaining("Gamma push"),
        expect.stringContaining("Alpha push"),
      ]);
      expect(buttons[0]).toHaveAttribute("aria-expanded", "true");
      expect(buttons[1]).toHaveAttribute("aria-expanded", "true");
      expect(buttons[2]).toHaveAttribute("aria-expanded", "false");
      // The pills count Ready, Approved and Cancelled, even when a count is 0.
      expect(buttons[0]).toHaveTextContent("1 Ready");
      expect(buttons[0]).toHaveTextContent("1 Approved");
      expect(buttons[0]).toHaveTextContent("1 Cancelled");
      expect(buttons[2]).toHaveTextContent("0 Ready");
      expect(screen.queryByText("Zed Done")).not.toBeInTheDocument();
    });

    it("opens and closes a campaign when its header is pressed", async () => {
      const user = userEvent.setup();
      render(<ReviewQueue />);
      const alpha = await screen.findByRole("button", { name: /Alpha push/ });

      await user.click(alpha);
      expect(await screen.findByText("Zed Done")).toBeInTheDocument();
      await user.click(alpha);
      expect(screen.queryByText("Zed Done")).not.toBeInTheDocument();
    });

    it("shows Ready, Approved and Cancelled sub-sections whose columns line up", async () => {
      const { container } = render(<ReviewQueue />);
      const beta = await screen.findByRole("region", { name: "Campaign Beta push" });

      expect(within(beta).getByRole("heading", { name: "Ready (1)" })).toBeInTheDocument();
      expect(within(beta).getByRole("heading", { name: "Approved (1)" })).toBeInTheDocument();
      expect(within(beta).getByRole("heading", { name: "Cancelled (1)" })).toBeInTheDocument();
      // Every table has the same fixed column set (Select, Lead, Company, Checks, Open).
      const tables = beta.querySelectorAll("table.review-table");
      expect(tables).toHaveLength(3);
      const columns = [...tables].map((t) => [...t.querySelectorAll("col")].map((c) => c.className));
      expect(columns[0]).toHaveLength(5);
      expect(columns[1]).toEqual(columns[0]);
      expect(columns[2]).toEqual(columns[0]);
      expect(container.querySelectorAll("table.review-table thead th")).toHaveLength(5 * 4);
    });

    it("scopes Select all clean and Approve selected to one campaign", async () => {
      mocks.bulk.mockResolvedValue({ data: { approved: ["a1"], skipped: [] } });
      const user = userEvent.setup();
      render(<ReviewQueue />);
      const beta = await screen.findByRole("region", { name: "Campaign Beta push" });

      await user.click(within(beta).getByRole("button", { name: "Select all 1 clean" }));
      // Only Beta's row is ticked; Gamma's checkbox is untouched.
      expect(screen.getByRole("checkbox", { name: "Select Ada Clean" })).toBeChecked();
      expect(screen.getByRole("checkbox", { name: "Select Zoe Clean" })).not.toBeChecked();

      await user.click(within(beta).getByRole("button", { name: "Approve selected (1)" }));
      const confirm = screen.getByRole("group", { name: "Confirm bulk approval" });
      expect(within(confirm).getByText(/Ada Clean/)).toBeInTheDocument();
      expect(within(confirm).queryByText(/Zoe Clean/)).not.toBeInTheDocument();
      await user.click(within(confirm).getByRole("button", { name: "Confirm approval" }));

      await waitFor(() => expect(mocks.bulk).toHaveBeenCalledWith({ body: { sequence_ids: ["a1"] } }));
    });
  });

  it("asks for one campaign's sequences when a campaign id is given", async () => {
    render(<ReviewQueue campaignId="c1" />);
    await screen.findByRole("heading", { name: "Ready (2)" });

    expect(mocks.list).toHaveBeenCalledWith({ query: { campaign_id: "c1", limit: 200, offset: 0 } });
  });

  it("offers a checkbox only on clean Ready rows", async () => {
    render(<ReviewQueue />);
    await screen.findByRole("heading", { name: "Ready (2)" });

    expect(screen.getByRole("checkbox", { name: "Select Ada Clean" })).toBeInTheDocument();
    expect(screen.queryByRole("checkbox", { name: "Select Bob Warned" })).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox", { name: "Select Cy Failed" })).not.toBeInTheDocument();
  });

  it("shows the list and asks for confirmation before approving, then reports what was left out", async () => {
    mocks.bulk.mockResolvedValue({
      data: { approved: ["s1"], skipped: [{ sequence_id: "s2", reason: "has_warnings_or_failures" }] },
    });
    const user = userEvent.setup();
    render(<ReviewQueue />);
    await user.click(await screen.findByRole("checkbox", { name: "Select Ada Clean" }));
    await user.click(screen.getByRole("button", { name: "Approve selected (1)" }));

    const confirm = screen.getByRole("group", { name: "Confirm bulk approval" });
    expect(within(confirm).getByText(/Ada Clean/)).toBeInTheDocument();
    expect(mocks.bulk).not.toHaveBeenCalled();

    await user.click(within(confirm).getByRole("button", { name: "Confirm approval" }));

    await waitFor(() => expect(mocks.bulk).toHaveBeenCalledWith({ body: { sequence_ids: ["s1"] } }));
    expect(await screen.findByText(/Approved 1 sequence\./)).toBeInTheDocument();
    expect(screen.getByText(/Bob Warned: Has a warning/)).toBeInTheDocument();
  });

  it("lets the rep cancel the confirmation without sending anything", async () => {
    const user = userEvent.setup();
    render(<ReviewQueue />);
    await user.click(await screen.findByRole("button", { name: "Select all 1 clean" }));
    await user.click(screen.getByRole("button", { name: "Approve selected (1)" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    expect(screen.queryByRole("group", { name: "Confirm bulk approval" })).not.toBeInTheDocument();
    expect(mocks.bulk).not.toHaveBeenCalled();
  });

  it("shows the server's refusal when the bulk approval fails", async () => {
    mocks.bulk.mockResolvedValue({ data: undefined, response: { status: 403 }, error: {} });
    const user = userEvent.setup();
    render(<ReviewQueue />);
    await user.click(await screen.findByRole("checkbox", { name: "Select Ada Clean" }));
    await user.click(screen.getByRole("button", { name: "Approve selected (1)" }));
    await user.click(screen.getByRole("button", { name: "Confirm approval" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("rep or an admin");
  });

  it("is read-only for an admin too: no checkboxes and no bulk buttons", async () => {
    mocks.role.current = "admin";
    render(<ReviewQueue />);
    await screen.findByRole("heading", { name: "Ready (2)" });

    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Approve selected/ })).not.toBeInTheDocument();
  });

  it("is read-only for a manager: no checkboxes and no bulk buttons", async () => {
    mocks.role.current = "manager";
    render(<ReviewQueue />);
    await screen.findByRole("heading", { name: "Ready (2)" });

    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Approve selected/ })).not.toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "Open" }).length).toBe(4);
  });

  it("says so when there is nothing to review, and shows a failed load", async () => {
    mocks.list.mockResolvedValueOnce({ data: { items: [], total: 0 } });
    const { unmount } = render(<ReviewQueue />);
    expect(await screen.findByText(/Nothing to review yet/)).toBeInTheDocument();
    unmount();

    mocks.list.mockResolvedValueOnce({ data: undefined, response: { status: 500 }, error: {} });
    render(<ReviewQueue />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong");
  });
});
