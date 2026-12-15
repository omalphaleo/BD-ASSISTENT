/**
 * Component tests for the campaign detail screen (task M4-B2).
 *
 * Needed so the summary, the per-lead status table, the rep's whole-campaign "Request approval for full campaign"
 * button (header action row, no count), the scope-aware request wording and the admin's "Approve all" (T-224, T-243), Submit and Retry, the refusal messages and the
 * automatic refresh while drafting cannot regress unnoticed. The generated API client is
 * faked, so no request is sent; the refresh interval is shortened so the test stays fast. Every
 * row below is synthetic.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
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
  requestAll: vi.fn(),
  approveAll: vi.fn(),
}));

// The detail page keeps its tab in the address (?tab=), so it needs the router hooks; no tab = Overview.
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/campaigns/c1",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/auth-context", () => ({
  useCurrentUser: () => ({ id: "admin1", role: mocks.role.current }),
}));
vi.mock("@/lib/campaigns/api", () => ({
  getCampaignCampaignsCampaignIdGet: mocks.get,
  listCampaignLeadsCampaignsCampaignIdLeadsGet: mocks.leads,
  submitCampaignCampaignsCampaignIdSubmitPost: mocks.submit,
  retryCampaignCampaignsCampaignIdRetryPost: mocks.retry,
  requestCampaignApprovalCampaignsCampaignIdRequestApprovalPost: mocks.requestAll,
  approveAllLeadsCampaignsCampaignIdApproveAllPost: mocks.approveAll,
  // The settings card reads the override comparison (T-358); no data keeps it hidden.
  getSettingsOverrideCampaignsCampaignIdSettingsOverrideGet: () => Promise.resolve({}),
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
  waiting_for_approval_count: 0,
  waiting_campaign_count: 0,
  waiting_lead_count: 0,
  approved_count: 0,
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

  /** Two Ready leads in review, one of them with the given approval state (synthetic). */
  function approvalPage(firstState: string, feedback: string | null = null) {
    const waiting = firstState === "requested";
    return {
      ...leadPage,
      items: [
        lead({
          person_id: "p1",
          name: "Ada Ready",
          sequence_id: "q1",
          sequence_status: waiting ? "waiting_for_approval" : "ready",
          approval_state: firstState,
          approval_feedback: feedback,
        }),
        lead({
          person_id: "p2",
          name: "Bob Ready",
          sequence_id: "q2",
          sequence_status: "ready",
          approval_state: "not_requested",
        }),
      ],
      total: 2,
    };
  }

  it("rep: Request approval for full campaign sits beside Review the drafts, has no count, and calls the whole-campaign endpoint once", async () => {
    mocks.get.mockResolvedValue({ data: { ...campaign, status: "awaiting_review" } });
    mocks.leads.mockResolvedValue({ data: approvalPage("not_requested") });
    mocks.requestAll.mockResolvedValue({ data: { changed_count: 2 } });
    const user = userEvent.setup();
    render(<CampaignDetail campaignId="c1" />);

    // There is no per-lead button in the table; the one button is in the top action row (T-249).
    const button = await screen.findByRole("button", { name: "Request approval for full campaign" });
    expect(screen.queryByRole("button", { name: /Request approval for all/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Request approval" })).toBeNull();
    expect(button.textContent).not.toMatch(/\d/);
    const review = screen.getByRole("link", { name: "Review the drafts" });
    expect(button.parentElement).toBe(review.parentElement);
    expect(button.parentElement).toHaveClass("campaign-header-actions");
    expect(review.compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // T-261: it is the shared primary Button (CSS-module classes), not the global `.button` class.
    expect(button).toHaveClass(/primary/);
    expect(button).not.toHaveClass(/secondary/);
    await user.click(button);

    expect(mocks.requestAll).toHaveBeenCalledWith({ path: { campaign_id: "c1" } });
    expect(mocks.requestAll).toHaveBeenCalledTimes(1);
  });

  it("rep: after the whole-campaign request the header shows a disabled Approval requested and no request button", async () => {
    mocks.get.mockResolvedValue({
      data: { ...campaign, status: "waiting_for_approval", waiting_campaign_count: 2 },
    });
    mocks.leads.mockResolvedValue({ data: approvalPage("requested") });
    render(<CampaignDetail campaignId="c1" />);

    const pending = await screen.findByRole("button", { name: "Approval requested" });

    expect(pending).toBeDisabled();
    expect(pending.parentElement).toHaveClass("campaign-header-actions");
    expect(screen.queryByRole("button", { name: "Request approval for full campaign" })).toBeNull();
  });

  it("rep: a waiting lead shows Waiting for approval and no Request approval button; the other lead is unaffected", async () => {
    mocks.get.mockResolvedValue({ data: { ...campaign, status: "waiting_for_approval" } });
    mocks.leads.mockResolvedValue({ data: approvalPage("requested") });
    render(<CampaignDetail campaignId="c1" />);

    const rowOf = async (name: string) => (await screen.findByText(name)).closest("tr")!;
    const waitingRow = await rowOf("Ada Ready");
    expect(within(waitingRow).getByText("Waiting for approval")).toBeInTheDocument();
    expect(within(waitingRow).queryByRole("button", { name: "Request approval" })).toBeNull();
    const otherRow = await rowOf("Bob Ready");
    expect(within(otherRow).getByText("Ready")).toBeInTheDocument();
    expect(within(otherRow).queryByText("Waiting for approval")).toBeNull();
    expect(within(otherRow).queryByRole("button", { name: "Request approval" })).toBeNull();
    expect(screen.getAllByText("Waiting for approval").length).toBeGreaterThan(1); // header badge too
  });

  it("rep: a rejected lead shows Rejected with the admin's feedback", async () => {
    mocks.get.mockResolvedValue({ data: { ...campaign, status: "awaiting_review" } });
    mocks.leads.mockResolvedValue({
      data: approvalPage("changes_requested", "Shorten the opening"),
    });
    render(<CampaignDetail campaignId="c1" />);

    const row = (await screen.findByText("Ada Ready")).closest("tr")!;
    expect(within(row).getByText("Rejected")).toBeInTheDocument();
    expect(within(row).getByText("Shorten the opening")).toBeInTheDocument();
  });

  it("rep: an approved lead has no Request approval button; the campaign shows Schedule Sending", async () => {
    mocks.get.mockResolvedValue({ data: { ...campaign, status: "approved", approved_count: 1 } });
    mocks.leads.mockResolvedValue({
      data: {
        ...leadPage,
        items: [
          lead({
            person_id: "p1",
            name: "Ada Ready",
            sequence_id: "q1",
            sequence_status: "approved",
            approval_state: "approved",
          }),
        ],
        total: 1,
      },
    });
    render(<CampaignDetail campaignId="c1" />);

    expect(await screen.findByRole("button", { name: "Schedule Sending" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Request approval" })).toBeNull();
  });

  it("rep: one approved and one Ready lead hide Schedule Sending and show the waiting text (T-371)", async () => {
    mocks.get.mockResolvedValue({ data: { ...campaign, status: "approved", approved_count: 1 } });
    mocks.leads.mockResolvedValue({
      data: {
        ...leadPage,
        items: [
          lead({ person_id: "p1", name: "Ada Ready", sequence_id: "q1", sequence_status: "approved" }),
          lead({ person_id: "p2", name: "Bob Ready", sequence_id: "q2", sequence_status: "ready" }),
        ],
        total: 2,
      },
    });
    render(<CampaignDetail campaignId="c1" />);

    expect(
      await screen.findByText("Waiting for all lead and special approvals before scheduling"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Schedule Sending" })).toBeNull();
  });

  it("admin: Status shows the request wording by scope; Approve all comes before Review the drafts only for a whole-campaign request", async () => {
    mocks.role.current = "admin";
    mocks.get.mockResolvedValue({
      data: { ...campaign, status: "waiting_for_approval", waiting_campaign_count: 1 },
    });
    const page = approvalPage("requested");
    page.items[0] = { ...page.items[0], approval_request_scope: "lead" } as (typeof page.items)[0];
    page.items[1] = {
      ...page.items[1],
      sequence_status: "waiting_for_approval",
      approval_state: "requested",
      approval_request_scope: "campaign",
      } as unknown as (typeof page.items)[0];
    page.items.push(
      lead({
        person_id: "p4",
        name: "Dee Draft",
        sequence_id: "q4",
        sequence_status: "ready",
        approval_state: "not_requested",
      }) as (typeof page.items)[0],
    );
    mocks.leads.mockResolvedValue({ data: { ...page, total: 3 } });
    render(<CampaignDetail campaignId="c1" />);

    const rowOf = async (name: string) => (await screen.findByText(name)).closest("tr")!;
    expect(screen.queryByRole("columnheader", { name: "Approval" })).toBeNull();
    expect(within(await rowOf("Ada Ready")).getByText("Special approval needed")).toBeInTheDocument();
    expect(within(await rowOf("Bob Ready")).getByText("Asking for approval")).toBeInTheDocument();
    const plain = await rowOf("Dee Draft");
    expect(within(plain).getByText("Ready")).toBeInTheDocument();
    expect(within(plain).queryByText(/approval/i)).toBeNull();
    expect(screen.queryByRole("button", { name: "Request approval" })).toBeNull();

    // "Approve all" sits right before "Review the drafts" in the header action bar.
    const approveAll = screen.getByRole("button", { name: "Approve all" });
    const review = screen.getByRole("link", { name: "Review the drafts" });
    expect(approveAll.compareDocumentPosition(review) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(approveAll.nextElementSibling).toBe(review);
  });

  it("admin: Approve all is hidden while waiting_campaign_count is 0 (single-lead requests only)", async () => {
    mocks.role.current = "admin";
    mocks.get.mockResolvedValue({
      data: { ...campaign, status: "waiting_for_approval", waiting_campaign_count: 0, waiting_lead_count: 1 },
    });
    const page = approvalPage("requested");
    page.items[0] = { ...page.items[0], approval_request_scope: "lead" } as (typeof page.items)[0];
    mocks.leads.mockResolvedValue({ data: page });
    render(<CampaignDetail campaignId="c1" />);

    expect(within((await screen.findByText("Ada Ready")).closest("tr")!).getByText("Special approval needed")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve all" })).toBeNull();
    expect(screen.getByRole("link", { name: "Review the drafts" })).toBeInTheDocument();
  });

  it("a manager sees no Approval column at all", async () => {
    mocks.role.current = "manager";
    mocks.get.mockResolvedValue({ data: { ...campaign, status: "waiting_for_approval" } });
    mocks.leads.mockResolvedValue({ data: approvalPage("requested") });
    render(<CampaignDetail campaignId="c1" />);

    await screen.findByText("Ada Ready");
    expect(screen.queryByRole("columnheader", { name: "Approval" })).toBeNull();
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
    expect(within(screen.getByRole("table", { name: "Leads of this campaign" })).getByText("Ready")).toBeInTheDocument();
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
    await waitFor(() => expect(screen.getByText("In review")).toBeInTheDocument());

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
    const filter = await screen.findByRole("combobox", { name: "Filter leads by email sequence status" });
    expect(within(screen.getByRole("region", { name: "Leads" })).getAllByRole("row")).toHaveLength(5); // header + 4 leads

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

    await user.selectOptions(filter, screen.getByRole("option", { name: "All email sequences" }));
    expect(within(screen.getByRole("region", { name: "Leads" })).getAllByRole("row")).toHaveLength(5);
  });

  it("a filter with no matches keeps the table headers and shows one full-width message row", async () => {
    const user = userEvent.setup();
    render(<CampaignDetail campaignId="c1" />);
    const filter = await screen.findByRole("combobox", { name: "Filter leads by email sequence status" });

    await user.selectOptions(filter, screen.getByRole("option", { name: "Approved" }));

    expect(screen.getByRole("columnheader", { name: "Name" })).toBeInTheDocument();
    const message = screen.getByText("No leads with this status on this page.");
    expect(message.closest("td")).toHaveAttribute("colspan", "5");
  });

  it("has no checkbox column and no bulk approve buttons any more", async () => {
    render(<CampaignDetail campaignId="c1" />);
    await screen.findByText("Ada Clean");

    expect(screen.queryAllByRole("checkbox")).toHaveLength(0);
    expect(screen.queryByRole("button", { name: /Select all ready|^Approve$/ })).toBeNull();
  });
});
