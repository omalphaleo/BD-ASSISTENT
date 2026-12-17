/**
 * Component tests for the Review list page (tasks M4-B5, T-211, T-535).
 *
 * Needed so the redesigned list (status cards with counts, search and sort, one expandable row per
 * campaign with Review and Open campaign buttons, lazily loaded Lead details, Email preview and
 * Validation results, numbered paging, and the loading, empty, no-match and error states) cannot
 * regress unnoticed, and so a rep and an admin are shown the same layout. The generated client,
 * the signed-in user and navigation are faked, so no request is sent; every row is synthetic.
 */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ComponentProps } from "react";

import ReviewQueue from "@/components/review/ReviewQueue";
import { formatDate } from "@/lib/campaigns/campaigns";

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  detail: vi.fn(),
  campaigns: vi.fn(),
  role: { current: "rep" },
}));

// The signed-in role decides which statuses count as "waiting for me" (display order only).
vi.mock("@/lib/auth-context", () => ({
  useCurrentUser: () => ({ role: mocks.role.current }),
}));
vi.mock("@/lib/review/api", () => ({
  listSequencesSequencesGet: mocks.list,
  getSequenceSequencesSequenceIdGet: mocks.detail,
}));
// Stands in for the campaign list endpoint that supplies each campaign's status and creation date.
vi.mock("@/lib/campaigns/api", () => ({
  listCampaignsCampaignsGet: mocks.campaigns,
}));

// next/link needs the Next.js router at runtime; a plain anchor is enough to check the targets.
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
    lead_email: `${id}@example.test`,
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

const Q1_ROWS = [
  row("s1", "Ada Clean"),
  row("s2", "Bob Warned", { warning_count: 2 }),
  row("s3", "Cy Failed", { status: "needs_attention", failure_count: 1, warning_count: 1 }),
  row("s4", "Di Done", { status: "approved" }),
  row("s5", "Ed Writing", { status: "generating" }),
];

/** A second campaign whose sequences all wait for approval, updated more recently than Q1. */
const BETA_ROWS = [
  row("w1", "Wes Waiting", {
    campaign_id: "c2",
    campaign_name: "Beta push",
    status: "waiting_for_approval",
    updated_at: "2026-12-05T10:00:00Z",
  }),
  row("w2", "Wil Waiting", {
    campaign_id: "c2",
    campaign_name: "Beta push",
    status: "waiting_for_approval",
    updated_at: "2026-12-05T11:00:00Z",
  }),
];

const ROWS = [...Q1_ROWS, ...BETA_ROWS];

const CAMPAIGN_ITEMS = [
  { id: "c1", status: "awaiting_review", created_at: "2026-11-20T09:00:00Z" },
  { id: "c2", status: "waiting_for_approval", created_at: "2026-12-01T09:00:00Z" },
];

/** The saved first sequence: one warned check, one passed check, in two emails. */
const DETAIL = {
  summary: Q1_ROWS[0],
  guidance: null,
  emails: [
    {
      step: 1,
      subject: "Quick idea for Ada Clean Corp",
      body: "Hello Ada,\n\nThis is the saved first email.",
      ai_sections: {},
      has_history: false,
      validation_status: "warning",
      checks: [
        { check: "length_limits", status: "warning", message: "The email is a little long.", ignored: false },
        { check: "formatting", status: "passed", message: "Style is fine.", ignored: false },
      ],
    },
    {
      step: 2,
      subject: "Following up",
      body: "Second email.",
      ai_sections: {},
      has_history: false,
      validation_status: "passed",
      checks: [{ check: "formatting", status: "passed", message: "Style is fine.", ignored: false }],
    },
  ],
};

/** The names of the campaign rows, in display order. */
function rowNames(): string[] {
  const list = screen.getByRole("list", { name: "Campaigns to review" });
  return within(list)
    .getAllByRole("button", { expanded: false })
    .map((button) => button.querySelector(".review-row-name")?.textContent ?? "");
}

describe("ReviewQueue", () => {
  beforeEach(() => {
    mocks.list.mockReset();
    mocks.detail.mockReset();
    mocks.campaigns.mockReset();
    mocks.role.current = "rep";
    window.sessionStorage.clear();
    mocks.list.mockResolvedValue({ data: { items: ROWS, total: ROWS.length } });
    mocks.detail.mockResolvedValue({ data: DETAIL });
    mocks.campaigns.mockResolvedValue({ data: { items: CAMPAIGN_ITEMS } });
  });

  it("shows the title and subtitle and one card with a count for each status the page filters by", async () => {
    render(<ReviewQueue />);

    expect(await screen.findByRole("heading", { name: "Review", level: 1 })).toBeInTheDocument();
    expect(screen.getByText(/7 email sequences\. Open one to read and edit it\./)).toBeInTheDocument();
    const cards = within(screen.getByRole("navigation", { name: "Sequence status" }));
    for (const [name, count] of [
      ["All campaigns", 7],
      ["Needs attention", 1],
      ["Ready", 2],
      ["Waiting for approval", 2],
      ["Approved", 1],
      ["Cancelled", 0],
    ] as const) {
      expect(cards.getByRole("button", { name: `${name}: ${count}` })).toBeInTheDocument();
    }
    // Generating stays in the rows and the counts of "All", but has no card of its own.
    expect(cards.queryByRole("button", { name: /Generating/ })).not.toBeInTheDocument();
    expect(cards.getByRole("button", { name: "All campaigns: 7" })).toHaveAttribute("aria-pressed", "true");
  });

  it("a status card keeps only the campaigns with that status, is highlighted, and All restores the list", async () => {
    const user = userEvent.setup();
    render(<ReviewQueue />);
    await screen.findByRole("list", { name: "Campaigns to review" });
    expect(rowNames()).toHaveLength(2);

    const waiting = screen.getByRole("button", { name: "Waiting for approval: 2" });
    await user.click(waiting);

    expect(waiting).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "All campaigns: 7" })).toHaveAttribute("aria-pressed", "false");
    expect(rowNames()).toEqual(["Beta push"]);

    await user.click(screen.getByRole("button", { name: "All campaigns: 7" }));
    expect(rowNames()).toHaveLength(2);
  });

  it("each row shows the name, the sequence count with the creation date, and the campaign's status badge", async () => {
    render(<ReviewQueue />);
    const list = await screen.findByRole("list", { name: "Campaigns to review" });

    // All five Q1 sequences count, whatever the card says.
    expect(within(list).getByText(`5 sequences, Created on ${formatDate("2026-11-20T09:00:00Z")}`)).toBeInTheDocument();
    expect(within(list).getByText(`2 sequences, Created on ${formatDate("2026-12-01T09:00:00Z")}`)).toBeInTheDocument();
    expect(within(list).getByText("In review")).toBeInTheDocument();
    expect(within(list).getByText("Waiting for approval")).toBeInTheDocument();
  });

  it("leaves out the status badge and the date when the campaign list cannot be read", async () => {
    mocks.campaigns.mockResolvedValue({ data: undefined, response: { status: 500 }, error: {} });
    render(<ReviewQueue />);
    const list = await screen.findByRole("list", { name: "Campaigns to review" });

    expect(within(list).getByText("5 sequences")).toBeInTheDocument();
    expect(within(list).queryByText(/Created on/)).not.toBeInTheDocument();
    expect(within(list).queryByText("In review")).not.toBeInTheDocument();
  });

  it("Review opens the campaign's first sequence in review order and Open campaign opens the campaign", async () => {
    render(<ReviewQueue />);
    await screen.findByRole("list", { name: "Campaigns to review" });

    // Ready comes first in review order, so Ada (s1) is the sequence for Q1 push.
    expect(screen.getByRole("link", { name: "Review Q1 push" })).toHaveAttribute("href", "/review/s1");
    expect(screen.getByRole("link", { name: "Open campaign Q1 push" })).toHaveAttribute("href", "/campaigns/c1");
    expect(screen.getByRole("link", { name: "Review Beta push" })).toHaveAttribute("href", "/review/w1");
    expect(screen.getByRole("link", { name: "Open campaign Beta push" })).toHaveAttribute("href", "/campaigns/c2");
  });

  it("searches by campaign, lead or company and updates the card counts", async () => {
    const user = userEvent.setup();
    render(<ReviewQueue />);
    await screen.findByRole("list", { name: "Campaigns to review" });
    const box = screen.getByRole("textbox", { name: "Search campaigns" });

    await user.type(box, "beta");
    expect(rowNames()).toEqual(["Beta push"]);
    expect(screen.getByRole("button", { name: "All campaigns: 2" })).toBeInTheDocument();

    await user.clear(box);
    await user.type(box, "cy fail");
    expect(rowNames()).toEqual(["Q1 push"]);
    expect(screen.getByRole("button", { name: "Needs attention: 1" })).toBeInTheDocument();

    await user.clear(box);
    await user.type(box, "ed writing corp");
    expect(rowNames()).toEqual(["Q1 push"]);
  });

  it("sorts by Recent by default, then by name when chosen", async () => {
    const user = userEvent.setup();
    render(<ReviewQueue />);
    await screen.findByRole("list", { name: "Campaigns to review" });

    // Beta push changed most recently.
    expect(rowNames()).toEqual(["Beta push", "Q1 push"]);
    expect(screen.getByRole("combobox", { name: "Sort by" })).toHaveValue("recent");

    await user.selectOptions(screen.getByRole("combobox", { name: "Sort by" }), "name");
    expect(rowNames()).toEqual(["Beta push", "Q1 push"]);
    await user.selectOptions(screen.getByRole("combobox", { name: "Sort by" }), "size");
    expect(rowNames()).toEqual(["Q1 push", "Beta push"]);
  });

  it("loads nothing about a sequence until its row is opened, then shows the three panels", async () => {
    const user = userEvent.setup();
    render(<ReviewQueue />);
    await screen.findByRole("list", { name: "Campaigns to review" });
    expect(mocks.detail).not.toHaveBeenCalled();
    expect(screen.queryByRole("region", { name: "Lead details" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Q1 push/ }));

    const lead = await screen.findByRole("region", { name: "Lead details" });
    expect(mocks.detail).toHaveBeenCalledTimes(1);
    expect(mocks.detail).toHaveBeenCalledWith({ path: { sequence_id: "s1" } });
    expect(within(lead).getByText("Ada Clean")).toBeInTheDocument();
    expect(within(lead).getByText("Ada Clean Corp")).toBeInTheDocument();
    expect(within(lead).getByText("s1@example.test")).toBeInTheDocument();

    const email = screen.getByRole("region", { name: "Email preview" });
    expect(within(email).getByText("Quick idea for Ada Clean Corp")).toBeInTheDocument();
    expect(within(email).getByText(/This is the saved first email\./)).toBeInTheDocument();

    const validation = screen.getByRole("region", { name: "Validation results" });
    expect(within(validation).getByText("Email 1: Length limits")).toBeInTheDocument();
    expect(within(validation).getByText("The email is a little long.")).toBeInTheDocument();
    expect(within(validation).getByText("2 of 3 checks passed")).toBeInTheDocument();
    // The campaign's other row stays closed and unloaded.
    expect(screen.queryAllByRole("region", { name: "Lead details" })).toHaveLength(1);
  });

  it("closing a row hides its panels again", async () => {
    const user = userEvent.setup();
    render(<ReviewQueue />);
    const toggle = await screen.findByRole("button", { name: /Q1 push/ });

    await user.click(toggle);
    await screen.findByRole("region", { name: "Lead details" });
    await user.click(toggle);

    expect(screen.queryByRole("region", { name: "Lead details" })).not.toBeInTheDocument();
    expect(toggle).toHaveAttribute("aria-expanded", "false");
  });

  it("shows a message with Try again when the opened sequence cannot be loaded", async () => {
    const user = userEvent.setup();
    mocks.detail.mockResolvedValueOnce({ data: undefined, response: { status: 404 }, error: {} });
    render(<ReviewQueue />);

    await user.click(await screen.findByRole("button", { name: /Q1 push/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("no longer exists");
    await user.click(screen.getByRole("button", { name: "Try again" }));

    expect(await screen.findByRole("region", { name: "Lead details" })).toBeInTheDocument();
  });

  it("pages the campaigns ten at a time with numbered pagination", async () => {
    const user = userEvent.setup();
    const many = Array.from({ length: 12 }, (_, index) =>
      row(`m${index}`, `Lead ${index}`, {
        campaign_id: `k${String(index).padStart(2, "0")}`,
        campaign_name: `Campaign ${String(index).padStart(2, "0")}`,
        updated_at: `2026-12-${String(index + 1).padStart(2, "0")}T10:00:00Z`,
      }),
    );
    mocks.list.mockResolvedValue({ data: { items: many, total: many.length } });
    render(<ReviewQueue />);
    await screen.findByRole("list", { name: "Campaigns to review" });

    expect(rowNames()).toHaveLength(10);
    expect(screen.getByText(/Showing 1–10 of 12 campaigns/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Page 2" }));

    expect(rowNames()).toHaveLength(2);
    expect(screen.getByText(/Showing 11–12 of 12 campaigns/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
  });

  it("an admin sees the same layout as a rep: six cards, search, sort and rows with both buttons", async () => {
    mocks.role.current = "admin";
    render(<ReviewQueue />);
    await screen.findByRole("list", { name: "Campaigns to review" });

    const cards = within(screen.getByRole("navigation", { name: "Sequence status" }));
    expect(cards.getAllByRole("button")).toHaveLength(6);
    expect(cards.getByRole("button", { name: "Waiting for approval: 2" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Search campaigns" })).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Sort by" })).toHaveValue("recent");
    expect(screen.getByRole("link", { name: "Review Q1 push" })).toHaveAttribute("href", "/review/s1");
    expect(screen.getByRole("link", { name: "Open campaign Beta push" })).toHaveAttribute("href", "/campaigns/c2");
    expect(rowNames()).toEqual(["Beta push", "Q1 push"]);
  });

  it("no match: says so and Clear filters restores the list", async () => {
    const user = userEvent.setup();
    render(<ReviewQueue />);
    await screen.findByRole("list", { name: "Campaigns to review" });

    await user.type(screen.getByRole("textbox", { name: "Search campaigns" }), "nobody");
    expect(await screen.findByText("No campaigns match")).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Campaigns to review" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Clear filters" }));

    expect(await screen.findByRole("list", { name: "Campaigns to review" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Search campaigns" })).toHaveValue("");
  });

  it("keeps the open rows, the card, the search and the sort when the list is shown again", async () => {
    const user = userEvent.setup();
    const first = render(<ReviewQueue />);
    await screen.findByRole("list", { name: "Campaigns to review" });
    await user.click(screen.getByRole("button", { name: /Q1 push/ }));
    await user.type(screen.getByRole("textbox", { name: "Search campaigns" }), "ada");
    await user.selectOptions(screen.getByRole("combobox", { name: "Sort by" }), "name");
    first.unmount(); // like opening a draft and pressing Back

    render(<ReviewQueue />);
    expect(await screen.findByRole("textbox", { name: "Search campaigns" })).toHaveValue("ada");
    expect(screen.getByRole("combobox", { name: "Sort by" })).toHaveValue("name");
    expect(screen.getByRole("button", { name: /Q1 push/ })).toHaveAttribute("aria-expanded", "true");
  });

  it("asks for one campaign's sequences when a campaign id is given, with its row open and its lead table", async () => {
    mocks.list.mockResolvedValue({ data: { items: Q1_ROWS, total: Q1_ROWS.length } });
    render(<ReviewQueue campaignId="c1" />);

    const table = await screen.findByRole("table", { name: "Q1 push: email sequences" });
    expect(mocks.list).toHaveBeenCalledWith({ query: { campaign_id: "c1", limit: 200, offset: 0 } });
    expect(screen.getByRole("link", { name: "Back to the campaign" })).toHaveAttribute("href", "/campaigns/c1");
    expect(within(table).getByRole("link", { name: "Review Ada Clean" })).toHaveAttribute("href", "/review/s1");
    for (const group of ["Ready (2)", "Needs attention (1)", "Generating (1)", "Approved (1)"]) {
      expect(within(table).getByRole("rowheader", { name: group })).toBeInTheDocument();
    }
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

    expect(await screen.findByRole("list", { name: "Campaigns to review" })).toBeInTheDocument();
  });

  it("says when the list is cut at the server's limit", async () => {
    mocks.list.mockResolvedValue({ data: { items: ROWS, total: 450 } });
    render(<ReviewQueue />);

    expect(await screen.findByText(/Showing the first 7 of 450 sequences/)).toBeInTheDocument();
  });
});
