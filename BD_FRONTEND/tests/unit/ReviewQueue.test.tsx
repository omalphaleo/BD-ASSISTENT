/**
 * Component tests for the review list (tasks M4-B5, T-211).
 *
 * Needed so the campaign panels (status badges that add up, Open campaign in the header and
 * reachable in collapsed and expanded panels without toggling them, one table with a group row
 * per status), the action-first order, the status tabs with counts, the search, the checks
 * wording, the remembered view and the loading, empty, no-match and error states cannot regress
 * unnoticed. The generated client, the signed-in user and navigation are faked, so no request is
 * sent; every row is synthetic.
 */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ComponentProps } from "react";

import ReviewQueue from "@/components/review/ReviewQueue";

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  role: { current: "rep" },
}));

// The signed-in role decides which statuses count as "waiting for me" (display order only).
vi.mock("@/lib/auth-context", () => ({
  useCurrentUser: () => ({ role: mocks.role.current }),
}));
vi.mock("@/lib/review/api", () => ({
  listSequencesSequencesGet: mocks.list,
}));

// next/link needs the Next.js router at runtime; a plain anchor is enough to check the targets.
// Keep link clicks in the rendered test DOM while preserving bubbling to detect accidental toggles.
vi.mock("next/link", () => ({
  default: ({ href, onClick, ...props }: ComponentProps<"a">) => (
    <a
      href={href}
      {...props}
      onClick={(event) => {
        event.preventDefault();
        onClick?.(event);
      }}
    />
  ),
}));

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
    approval_state: "not_requested",
    approval_feedback: null,
    owner_id: "u1",
    updated_at: "2026-11-30T10:00:00Z",
    ...overrides,
  };
}

const ROWS = [
  row("s1", "Ada Clean"),
  row("s2", "Bob Warned", { warning_count: 2 }),
  row("s3", "Cy Failed", { status: "needs_attention", failure_count: 1, warning_count: 1, ignored_count: 1 }),
  row("s4", "Di Done", { status: "approved" }),
  row("s5", "Ed Writing", { status: "generating" }),
];

/** A campaign whose only sequences wait for approval: the old header showed 0 for every count. */
const WAITING_ONLY = [
  row("w1", "Wes Waiting", { campaign_id: "c2", campaign_name: "Beta push", status: "waiting_for_approval" }),
  row("w2", "Wil Waiting", { campaign_id: "c2", campaign_name: "Beta push", status: "waiting_for_approval" }),
];

describe("ReviewQueue", () => {
  beforeEach(() => {
    mocks.list.mockReset();
    mocks.role.current = "rep";
    window.sessionStorage.clear();
    mocks.list.mockResolvedValue({ data: { items: ROWS, total: ROWS.length } });
  });

  it("shows the title with the number of sequences and a tab with a count for every status", async () => {
    render(<ReviewQueue />);

    expect(await screen.findByRole("heading", { name: "Review", level: 1 })).toBeInTheDocument();
    expect(screen.getByText(/5 email sequences/)).toBeInTheDocument();
    const tabs = within(screen.getByRole("navigation", { name: "Sequence status" }));
    for (const [name, count] of [
      ["All", "5"],
      ["Ready", "2"],
      ["Needs attention", "1"],
      ["Waiting for approval", "0"],
      ["Generating", "1"],
      ["Approved", "1"],
      ["Cancelled", "0"],
    ]) {
      expect(tabs.getByRole("button", { name: `${name}${count}` })).toBeInTheDocument();
    }
  });

  it("one table per campaign with a group row per status, clickable rows and a Review action", async () => {
    render(<ReviewQueue />);
    const table = await screen.findByRole("table", { name: "Q1 push: email sequences" });

    for (const group of ["Ready (2)", "Needs attention (1)", "Generating (1)", "Approved (1)"]) {
      expect(within(table).getByRole("rowheader", { name: group })).toBeInTheDocument();
    }
    expect(within(table).getByRole("link", { name: "Ada Clean" })).toHaveAttribute("href", "/review/s1");
    expect(within(table).getByRole("link", { name: "Review Ada Clean" })).toHaveAttribute("href", "/review/s1");
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Approve( all)?$|Select all/ })).not.toBeInTheDocument();
  });

  it("the header has one badge per status with sequences, adding up to the panel, plus Open campaign", async () => {
    render(<ReviewQueue />);
    const toggle = await screen.findByRole("button", { name: /Q1 push/ });

    expect(within(toggle).getByText("2 Ready")).toBeInTheDocument();
    expect(within(toggle).getByText("1 Needs attention")).toBeInTheDocument();
    expect(within(toggle).getByText("1 Generating")).toBeInTheDocument();
    expect(within(toggle).getByText("1 Approved")).toBeInTheDocument();
    // No badge for an empty status, so a zero never appears.
    expect(within(toggle).queryByText(/^0 /)).not.toBeInTheDocument();
    expect(toggle.textContent).not.toContain("Cancelled");
    // The link sits beside the toggle, not inside the button.
    expect(within(toggle).queryByRole("link")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open campaign" })).toHaveAttribute("href", "/campaigns/c1");
  });

  it("a campaign whose sequences are all waiting for approval shows that count, not zeros", async () => {
    mocks.list.mockResolvedValue({ data: { items: WAITING_ONLY, total: 2 } });
    render(<ReviewQueue />);

    const toggle = await screen.findByRole("button", { name: /Beta push/ });
    expect(within(toggle).getByText("2 Waiting for approval")).toBeInTheDocument();
    expect(toggle.textContent).not.toMatch(/\b0 /);
  });

  it("keeps Open campaign available in a collapsed and an expanded panel without toggling it", async () => {
    const user = userEvent.setup();
    render(<ReviewQueue />);
    const toggle = await screen.findByRole("button", { name: /Q1 push/ });
    const link = screen.getByRole("link", { name: "Open campaign" });

    // Expanded (or collapsed) as rendered: clicking the link must not change the panel state.
    const before = toggle.getAttribute("aria-expanded");
    await user.click(link);
    expect(toggle).toHaveAttribute("aria-expanded", before ?? "");

    // Flip the panel, then check the link is still there and still does not toggle it.
    await user.click(toggle);
    const flipped = toggle.getAttribute("aria-expanded");
    expect(flipped).not.toBe(before);
    expect(screen.getByRole("link", { name: "Open campaign" })).toHaveAttribute("href", "/campaigns/c1");
    await user.click(screen.getByRole("link", { name: "Open campaign" }));
    expect(toggle).toHaveAttribute("aria-expanded", flipped ?? "");
  });

  it("shows 'All checks passed' or the number of issues with the split", async () => {
    render(<ReviewQueue />);
    await screen.findByRole("table");

    expect(screen.getAllByText(/All checks passed/)).toHaveLength(2); // s1 and the approved s4
    // Bob has two warnings and Cy one failure plus one warning: two issues each.
    expect(screen.getAllByText(/2 issues/)).toHaveLength(2);
    expect(screen.getByText("2 warnings")).toBeInTheDocument();
    expect(screen.getByText("1 failed · 1 warning · 1 ignored")).toBeInTheDocument();
    expect(screen.getByText("Not checked yet")).toBeInTheDocument(); // still generating: never a pass
  });

  it("puts campaigns waiting for a rep first (Ready or Needs attention), the rest by name", async () => {
    mocks.list.mockResolvedValue({
      data: {
        items: [
          row("a1", "Zed", { campaign_id: "c9", campaign_name: "Alpha push", status: "approved" }),
          ...WAITING_ONLY,
          row("r1", "Rae Ready", { campaign_id: "c5", campaign_name: "Zulu push" }),
        ],
        total: 4,
      },
    });
    render(<ReviewQueue />);
    await screen.findByRole("button", { name: /Zulu push/ });

    const names = screen.getAllByRole("button", { expanded: undefined }).map((b) => b.textContent ?? "");
    const order = ["Zulu push", "Alpha push", "Beta push"].map((n) => names.findIndex((t) => t.includes(n)));
    expect(order).toEqual([...order].sort((a, b) => a - b));
  });

  it("puts campaigns waiting for approval first for an admin", async () => {
    mocks.role.current = "admin";
    mocks.list.mockResolvedValue({
      data: {
        items: [
          row("a1", "Zed", { campaign_id: "c9", campaign_name: "Alpha push", status: "approved" }),
          ...WAITING_ONLY,
        ],
        total: 3,
      },
    });
    render(<ReviewQueue />);
    await screen.findByRole("button", { name: /Beta push/ });

    const toggles = screen.getAllByRole("button").filter((b) => b.hasAttribute("aria-expanded"));
    expect(toggles[0]).toHaveTextContent("Beta push");
    expect(toggles[0]).toHaveAttribute("aria-expanded", "true");
    expect(toggles[1]).toHaveAttribute("aria-expanded", "false");
  });

  it("a status tab keeps only that status, and the badges add up to the visible rows", async () => {
    const user = userEvent.setup();
    render(<ReviewQueue />);
    await screen.findByRole("table");

    await user.click(screen.getByRole("button", { name: "Ready2" }));

    const toggle = screen.getByRole("button", { name: /Q1 push/ });
    expect(within(toggle).getByText("2 Ready")).toBeInTheDocument();
    expect(toggle.textContent).not.toContain("Approved");
    expect(screen.queryByText("Di Done")).not.toBeInTheDocument();
  });

  it("searches by campaign, lead or company and updates the tab counts", async () => {
    const user = userEvent.setup();
    render(<ReviewQueue />);
    await screen.findByRole("table");
    const box = screen.getByLabelText("Search by campaign, lead or company");

    await user.type(box, "cy fail");
    expect(screen.getByRole("link", { name: "Cy Failed" })).toBeInTheDocument();
    expect(screen.queryByText("Ada Clean")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "All1" })).toBeInTheDocument();

    await user.clear(box);
    await user.type(box, "ed writing corp");
    expect(screen.getByRole("link", { name: "Ed Writing" })).toBeInTheDocument();
    await user.clear(box);
    await user.type(box, "q1 push");
    expect(screen.getByRole("button", { name: "All5" })).toBeInTheDocument();
  });

  it("no match: says so and Clear filters restores the list", async () => {
    const user = userEvent.setup();
    render(<ReviewQueue />);
    await screen.findByRole("table");

    await user.type(screen.getByLabelText("Search by campaign, lead or company"), "nobody");
    expect(await screen.findByText("No sequences match")).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Clear filters" }));

    expect(await screen.findByRole("table")).toBeInTheDocument();
    expect(screen.getByLabelText("Search by campaign, lead or company")).toHaveValue("");
  });

  it("keeps the open panels, the tab and the search when the list is shown again", async () => {
    const user = userEvent.setup();
    const first = render(<ReviewQueue />);
    await screen.findByRole("table");
    await user.click(screen.getByRole("button", { name: /Q1 push/ })); // close the open panel
    await user.type(screen.getByLabelText("Search by campaign, lead or company"), "ada");
    await user.click(screen.getByRole("button", { name: "All1" }));
    first.unmount(); // like opening a draft and pressing Back

    render(<ReviewQueue />);
    expect(await screen.findByLabelText("Search by campaign, lead or company")).toHaveValue("ada");
    expect(screen.getByRole("button", { name: /Q1 push/ })).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("asks for one campaign's sequences when a campaign id is given, with its panel open", async () => {
    render(<ReviewQueue campaignId="c1" />);
    await screen.findByRole("table");

    expect(mocks.list).toHaveBeenCalledWith({ query: { campaign_id: "c1", limit: 200, offset: 0 } });
    expect(screen.getByRole("link", { name: "Back to the campaign" })).toHaveAttribute("href", "/campaigns/c1");
  });

  it("shows a skeleton while loading", () => {
    mocks.list.mockReturnValue(new Promise(() => {}));
    render(<ReviewQueue />);

    expect(screen.getByRole("heading", { name: "Review", level: 1 })).toBeInTheDocument();
    expect(screen.getByText("Loading…")).toBeInTheDocument();
  });

  it("says so when there is nothing to review", async () => {
    mocks.list.mockResolvedValueOnce({ data: { items: [], total: 0 } });
    render(<ReviewQueue />);

    expect(await screen.findByText("Nothing to review yet")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to campaigns" })).toHaveAttribute("href", "/campaigns");
    expect(screen.queryByRole("navigation", { name: "Sequence status" })).not.toBeInTheDocument();
  });

  it("shows a failed load with Retry, and Retry loads again", async () => {
    const user = userEvent.setup();
    mocks.list.mockResolvedValueOnce({ data: undefined, response: { status: 500 }, error: {} });
    render(<ReviewQueue />);

    expect(await screen.findByText("Couldn't load the review list")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Something went wrong");
    await user.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByRole("table")).toBeInTheDocument();
  });

  it("says when the list is cut at the server's limit", async () => {
    mocks.list.mockResolvedValue({ data: { items: ROWS, total: 450 } });
    render(<ReviewQueue />);

    expect(await screen.findByText(/Showing the first 5 of 450 sequences/)).toBeInTheDocument();
  });
});
