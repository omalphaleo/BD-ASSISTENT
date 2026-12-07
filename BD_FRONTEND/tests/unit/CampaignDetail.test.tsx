/**
 * Component tests for the campaign detail screen (task M4-B2).
 *
 * Needed so the summary, the per-lead status table, Submit and Retry, the refusal messages and
 * the automatic refresh while drafting cannot regress unnoticed. The generated API client is
 * faked, so no request is sent; the refresh interval is shortened so the test stays fast. Every
 * row below is synthetic.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import CampaignDetail from "@/components/campaigns/CampaignDetail";

const mocks = vi.hoisted(() => ({
  push: vi.fn(),
  role: { current: "rep" },
  get: vi.fn(),
  leads: vi.fn(),
  submit: vi.fn(),
  retry: vi.fn(),
  bulk: vi.fn(),
}));

// Stands in for the Next.js router so "Review selected" can be asserted without navigating.
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: mocks.push }) }));
vi.mock("@/lib/auth-context", () => ({ useCurrentUser: () => ({ role: mocks.role.current }) }));
vi.mock("@/lib/campaigns/api", () => ({
  getCampaignCampaignsCampaignIdGet: mocks.get,
  listCampaignLeadsCampaignsCampaignIdLeadsGet: mocks.leads,
  submitCampaignCampaignsCampaignIdSubmitPost: mocks.submit,
  bulkApproveSequencesBulkApprovePost: mocks.bulk,
  retryCampaignCampaignsCampaignIdRetryPost: mocks.retry,
  approveDraftsCampaignsCampaignIdApproveDraftsPost: mocks.signOff,
}));
// A short refresh interval keeps the polling test fast; everything else stays real.
vi.mock("@/lib/campaigns/campaigns", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/campaigns/campaigns")>()),
  POLL_INTERVAL_MS: 20,
}));

const campaign = {
  id: "c1",
  name: "Q1 push",
  status: "draft",
  owner: { id: "u1", email: "rep1@example.com" },
  mailbox_id: null,
  sequence_config: { follow_up_1_business_day: 3, follow_up_2_business_day: 7 },
  target_completion_date: null,
  lead_count: 3,
  eligible_count: 2,
  excluded_count: 1,
  exclusions: [{ reason: "opted_out", count: 1 }],
  drafts_approved: false,
  created_at: "2026-11-29T10:00:00Z",
  updated_at: "2026-11-29T10:00:00Z",
};

function lead(overrides: Record<string, unknown>) {
  return {
    person_id: "p1",
    name: "Jane Doe",
    title: "CTO",
    company_name: "Acme",
    eligibility_result: "eligible",
    exclusion_reason: null,
    sequence_id: null,
    sequence_status: null,
    ...overrides,
  };
}

const leadPage = {
  items: [
    lead({ person_id: "p1", name: "Ada Ready", sequence_id: "q1", sequence_status: "ready" }),
    lead({ person_id: "p2", name: "Bob Busy", sequence_id: "q2", sequence_status: "generating" }),
    lead({
      person_id: "p3",
      name: "Cy Out",
      eligibility_result: "excluded",
      exclusion_reason: "opted_out",
    }),
  ],
  total: 3,
  limit: 50,
  offset: 0,
};

describe("CampaignDetail", () => {
  beforeEach(() => {
    Object.values(mocks).forEach((mock) => "mockReset" in mock && mock.mockReset());
    mocks.role.current = "rep";
    mocks.get.mockResolvedValue({ data: campaign });
    mocks.leads.mockResolvedValue({ data: leadPage });
  });

  it("lets an admin sign off the drafts with Approve all; the rep's Approve all ready waits for it", async () => {
    mocks.role.current = "admin";
    const awaiting = { ...campaign, status: "awaiting_review" };
    mocks.get.mockResolvedValue({ data: awaiting });
    mocks.signOff.mockResolvedValue({ data: { ...awaiting, drafts_approved: true } });
    const user = userEvent.setup();
    const { unmount } = render(<CampaignDetail campaignId="c1" />);

    await user.click(await screen.findByRole("button", { name: "Approve all" }));

    expect(mocks.signOff).toHaveBeenCalledWith({ path: { campaign_id: "c1" } });
    unmount();

    mocks.role.current = "rep";
    render(<CampaignDetail campaignId="c1" />);
    expect(await screen.findByRole("button", { name: /Approve all ready/ })).toBeDisabled();
  });

  it("enables the rep's Approve all ready once the admin signed off", async () => {
    mocks.get.mockResolvedValue({
      data: { ...campaign, status: "awaiting_review", drafts_approved: true },
    });
    mocks.leads.mockResolvedValue({ data: { ...leadPage, ready_count: 1 } });
    render(<CampaignDetail campaignId="c1" />);

    expect(await screen.findByRole("button", { name: /Approve all ready/ })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Approve all" })).not.toBeInTheDocument();
  });

  it("hides Submit and Retry for an admin and a manager: only the rep submits", async () => {
    for (const role of ["admin", "manager"]) {
      mocks.role.current = role;
      mocks.get.mockResolvedValue({ data: campaign });
      const { unmount } = render(<CampaignDetail campaignId="c1" />);
      await screen.findByRole("heading", { name: "Q1 push" });
      expect(screen.queryByRole("button", { name: "Submit for drafting" })).not.toBeInTheDocument();
      unmount();
    }
    mocks.role.current = "admin";
    mocks.get.mockResolvedValue({ data: { ...campaign, status: "generating" } });
    render(<CampaignDetail campaignId="c1" />);
    await screen.findByRole("heading", { name: "Q1 push" });
    expect(screen.queryByRole("button", { name: "Retry drafting" })).not.toBeInTheDocument();
  });

  it("shows the summary and the per-lead status, with review links only for drafted sequences", async () => {
    render(<CampaignDetail campaignId="c1" />);

    expect(await screen.findByRole("heading", { name: "Q1 push" })).toBeInTheDocument();
    expect(screen.getByText("Draft")).toBeInTheDocument();
    expect(screen.getByText("Excluded: Opted out")).toBeInTheDocument();
    expect(screen.getByText("Ready")).toBeInTheDocument();
    const links = screen.getAllByRole("link", { name: "Open" });
    expect(links).toHaveLength(1);
    expect(links[0]).toHaveAttribute("href", "/review/q1");
    expect(screen.getByText(/planned: the completion estimate arrives with sending/)).toBeInTheDocument();
  });

  it("submits a draft and reloads", async () => {
    mocks.submit.mockResolvedValue({ data: { ...campaign, status: "generating" } });
    const user = userEvent.setup();
    render(<CampaignDetail campaignId="c1" />);
    await user.click(await screen.findByRole("button", { name: "Submit for drafting" }));

    expect(mocks.submit).toHaveBeenCalledWith({ path: { campaign_id: "c1" } });
    expect(await screen.findByRole("status")).toHaveTextContent("Submitted.");
  });

  it("shows the server's refusal when a submit is not allowed", async () => {
    mocks.submit.mockResolvedValue({ data: undefined, response: { status: 403 }, error: {} });
    const user = userEvent.setup();
    render(<CampaignDetail campaignId="c1" />);
    await user.click(await screen.findByRole("button", { name: "Submit for drafting" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Not permitted");
  });

  it("offers Retry for a generating campaign with an unfinished lead and calls the retry route", async () => {
    mocks.get.mockResolvedValue({ data: { ...campaign, status: "generating" } });
    mocks.retry.mockResolvedValue({ data: { ...campaign, status: "generating" } });
    const user = userEvent.setup();
    render(<CampaignDetail campaignId="c1" />);
    await user.click(await screen.findByRole("button", { name: "Retry drafting" }));

    expect(mocks.retry).toHaveBeenCalledWith({ path: { campaign_id: "c1" } });
    expect(await screen.findByText("Drafting was queued again.")).toBeInTheDocument();
  });

  it("refreshes by itself while generating and stops once the campaign leaves that state", async () => {
    mocks.get
      .mockResolvedValueOnce({ data: { ...campaign, status: "generating" } })
      .mockResolvedValue({ data: { ...campaign, status: "awaiting_review" } });
    render(<CampaignDetail campaignId="c1" />);

    await screen.findByText("The emails are being written. This page refreshes by itself.");
    await waitFor(() => expect(screen.getByText("Awaiting review")).toBeInTheDocument());

    // Let a request that was already in flight when the status changed finish (it lands late
    // under load), then count: no further request may follow once polling has stopped.
    await new Promise((resolve) => setTimeout(resolve, 60));
    const callsAfterStop = mocks.get.mock.calls.length;
    await new Promise((resolve) => setTimeout(resolve, 120));
    expect(mocks.get.mock.calls.length).toBe(callsAfterStop);
  });

  it("shows a fixed message when the campaign cannot be loaded", async () => {
    mocks.get.mockResolvedValue({ data: undefined, response: { status: 404 }, error: {} });
    render(<CampaignDetail campaignId="c1" />);

    expect(await screen.findByRole("alert")).toHaveTextContent("no longer exists");
  });

  it("pages the lead table", async () => {
    mocks.leads.mockResolvedValue({ data: { ...leadPage, total: 120 } });
    const user = userEvent.setup();
    render(<CampaignDetail campaignId="c1" />);
    await user.click(await screen.findByRole("button", { name: "Next" }));

    await waitFor(() =>
      expect(mocks.leads).toHaveBeenLastCalledWith({
        path: { campaign_id: "c1" },
        query: { limit: 50, offset: 50 },
      }),
    );
  });

  it("places Back to campaigns in the header action bar and wraps details and leads in cards", async () => {
    render(<CampaignDetail campaignId="c1" />);

    expect(await screen.findByRole("heading", { name: "Q1 push" })).toBeInTheDocument();
    const header = screen.getByRole("banner");
    expect(header).toContainElement(screen.getByRole("link", { name: "Back to campaigns" }));
    expect(screen.getByRole("region", { name: "Campaign details" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Leads" })).toBeInTheDocument();
  });
});

describe("CampaignDetail lead table: failed-check highlight and status filter", () => {
  // Four sequences: clean Ready, Ready with a warning, still generating, needs attention.
  const mixedPage = {
    items: [
      lead({ person_id: "p1", name: "Ada Clean", sequence_id: "q1", sequence_status: "ready" }),
      lead({
        person_id: "p2",
        name: "Bob Warned",
        sequence_id: "q2",
        sequence_status: "ready",
        warning_count: 1,
      }),
      lead({ person_id: "p3", name: "Cy Busy", sequence_id: "q3", sequence_status: "generating" }),
      lead({
        person_id: "p4",
        name: "Di Stuck",
        sequence_id: "q4",
        sequence_status: "needs_attention",
        failure_count: 1,
      }),
    ],
    total: 4,
    ready_count: 2,
    limit: 50,
    offset: 0,
  };

  beforeEach(() => {
    Object.values(mocks).forEach((mock) => "mockReset" in mock && mock.mockReset());
    mocks.role.current = "rep";
    mocks.get.mockResolvedValue({ data: { ...campaign, status: "awaiting_review" } });
    mocks.leads.mockResolvedValue({ data: mixedPage });
  });

  it("marks only rows with a warning, a failure or a needs-attention status", async () => {
    render(<CampaignDetail campaignId="c1" />);
    const rowOf = async (name: string) => (await screen.findByText(name)).closest("tr");

    expect(await rowOf("Bob Warned")).toHaveClass("campaign-row-attention");
    expect(await rowOf("Di Stuck")).toHaveClass("campaign-row-attention");
    expect(await rowOf("Ada Clean")).not.toHaveClass("campaign-row-attention");
    expect(await rowOf("Cy Busy")).not.toHaveClass("campaign-row-attention");
  });

  it("the dropdown shows All, Ready and Needs attention rows strictly by their own status", async () => {
    const user = userEvent.setup();
    render(<CampaignDetail campaignId="c1" />);
    const filter = await screen.findByRole("combobox", { name: "Filter leads by sequence status" });
    expect(screen.getByRole("button", { name: "Review selected" })).toBeInTheDocument();
    expect(screen.getAllByRole("row")).toHaveLength(5); // header + 4 leads

    await user.selectOptions(filter, screen.getByRole("option", { name: "Ready" }));
    expect(screen.getByText("Ada Clean")).toBeInTheDocument();
    expect(screen.getByText("Bob Warned")).toBeInTheDocument();
    expect(screen.queryByText("Cy Busy")).not.toBeInTheDocument();
    expect(screen.queryByText("Di Stuck")).not.toBeInTheDocument();

    await user.selectOptions(filter, screen.getByRole("option", { name: "Needs attention" }));
    expect(screen.getByText("Di Stuck")).toBeInTheDocument();
    expect(screen.queryByText("Ada Clean")).not.toBeInTheDocument();

    await user.selectOptions(filter, screen.getByRole("option", { name: "Generating" }));
    expect(screen.getByText("Cy Busy")).toBeInTheDocument();
    expect(screen.queryByText("Ada Clean")).not.toBeInTheDocument();

    await user.selectOptions(filter, screen.getByRole("option", { name: "All sequences" }));
    expect(screen.getAllByRole("row")).toHaveLength(5);
  });

  it("a filter with no matches keeps the table headers and shows one full-width message row", async () => {
    const user = userEvent.setup();
    render(<CampaignDetail campaignId="c1" />);
    const filter = await screen.findByRole("combobox", { name: "Filter leads by sequence status" });

    await user.selectOptions(filter, screen.getByRole("option", { name: "Approved" }));

    expect(screen.getByRole("columnheader", { name: "Name" })).toBeInTheDocument();
    const message = screen.getByText("No leads with this status on this page.");
    expect(message.closest("td")).toHaveAttribute("colspan", "6"); // rep: checkbox + 5 columns
  });

  it("Select all ready ticks Ready rows, warned ones too; Review selected opens review and never approves", async () => {
    const user = userEvent.setup();
    render(<CampaignDetail campaignId="c1" />);
    await screen.findByText("Ada Clean");

    // Nothing ticked yet: Review selected is disabled.
    expect(screen.getByRole("button", { name: "Review selected" })).toBeDisabled();

    // Two Ready rows are tickable; the generating and needs-attention rows are not.
    expect(screen.getAllByRole("checkbox")).toHaveLength(2);
    expect(screen.queryByRole("checkbox", { name: "Select Cy Busy" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Select all ready" }));
    expect(screen.getByRole("checkbox", { name: "Select Ada Clean" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Select Bob Warned" })).toBeChecked();

    await user.click(screen.getByRole("checkbox", { name: "Select Bob Warned" }));
    const review = screen.getByRole("button", { name: "Review selected" });
    expect(review).toBeEnabled();
    await user.click(review);
    expect(mocks.push).toHaveBeenCalledWith("/review/q1");
    expect(mocks.bulk).not.toHaveBeenCalled(); // nothing is approved from this page
  });
});
