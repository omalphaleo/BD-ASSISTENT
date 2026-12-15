/**
 * Component tests for the search box in the campaign detail Leads card (T-250).
 *
 * Needed so the box keeps filtering only what is shown: it matches name, title and company
 * (case-insensitive, extra spaces ignored), combines with the "All email sequences" filter, makes the
 * lead count read "1 of 2 leads", shows one "No leads match your search" row under the kept
 * header, clears with the x button, and never changes what the approval buttons act on. The
 * generated API client is faked; every lead is synthetic.
 */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import CampaignDetail from "@/components/campaigns/CampaignDetail";
import { filterLeadsBySearch } from "@/lib/campaigns/campaigns";
import type { CampaignLeadResponse } from "@/lib/api/types.gen";

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  leads: vi.fn(),
  requestAll: vi.fn(),
}));

vi.mock("@/lib/auth-context", () => ({ useCurrentUser: () => ({ id: "rep1", role: "rep" }) }));
vi.mock("@/lib/campaigns/api", () => ({
  getCampaignCampaignsCampaignIdGet: mocks.get,
  listCampaignLeadsCampaignsCampaignIdLeadsGet: mocks.leads,
  submitCampaignCampaignsCampaignIdSubmitPost: vi.fn(),
  retryCampaignCampaignsCampaignIdRetryPost: vi.fn(),
  requestCampaignApprovalCampaignsCampaignIdRequestApprovalPost: mocks.requestAll,
  approveAllLeadsCampaignsCampaignIdApproveAllPost: vi.fn(),
  getSettingsOverrideCampaignsCampaignIdSettingsOverrideGet: () => Promise.resolve({}),
}));
// The detail page keeps its tab in the address (?tab=), so it needs the router hooks; no tab = Overview.
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/campaigns/c1",
  useSearchParams: () => new URLSearchParams(),
}));

const campaign = {
  id: "c1",
  name: "Q1 push",
  status: "awaiting_review",
  owner: { id: "rep1", email: "rep1@example.com" },
  mailbox_id: null,
  sequence_config: { follow_up_1_business_day: 3, follow_up_2_business_day: 7 },
  target_completion_date: null,
  lead_count: 2,
  eligible_count: 2,
  excluded_count: 0,
  exclusions: [],
  waiting_for_approval_count: 0,
  waiting_campaign_count: 0,
  waiting_lead_count: 0,
  approved_count: 0,
  created_at: "2026-12-09T10:00:00Z",
  updated_at: "2026-12-09T10:00:00Z",
};

/** A synthetic Ready or Generating lead. */
function lead(overrides: Record<string, unknown>) {
  return {
    person_id: "p1",
    name: "Jane Doe",
    title: "CTO",
    company_name: "Acme",
    eligibility_result: "eligible",
    exclusion_reason: null,
    sequence_id: "q1",
    sequence_status: "ready",
    approval_state: "not_requested",
    ...overrides,
  };
}

const PAGE = {
  items: [
    lead({ person_id: "p1", name: "Ada Lovelace", title: "Chief Engineer", company_name: "Analytical Co", sequence_id: "q1" }),
    lead({
      person_id: "p2",
      name: "Bob Builder",
      title: "Foreman",
      company_name: "Acme Works",
      sequence_id: "q2",
      sequence_status: "generating",
    }),
  ],
  total: 2,
  limit: 50,
  offset: 0,
};

const box = () => screen.getByPlaceholderText("Search name, title or company");

describe("campaign Leads card search", () => {
  beforeEach(() => {
    Object.values(mocks).forEach((mock) => mock.mockReset());
    mocks.get.mockResolvedValue({ data: campaign });
    mocks.leads.mockResolvedValue({ data: PAGE });
  });

  it("shows the box beside the paperclip, in the card header row", async () => {
    render(<CampaignDetail campaignId="c1" />);

    const attachments = await screen.findByRole("button", { name: "Attachments" });

    expect(box().closest(".campaign-card-head-actions")).toBe(attachments.parentElement);
    expect(screen.getByText("2 leads")).toBeInTheDocument();
  });

  it.each([
    // Runs of spaces collapse to one, so "  ADA   LOVELACE " finds "Ada Lovelace".
    ["name", "  ADA   LOVELACE ", "Ada Lovelace", "Bob Builder"],
    ["title", "foreman", "Bob Builder", "Ada Lovelace"],
    ["company", "analytical", "Ada Lovelace", "Bob Builder"],
  ])("matches the %s, ignoring case and extra spaces", async (_field, text, shown, hidden) => {
    const user = userEvent.setup();
    render(<CampaignDetail campaignId="c1" />);
    await screen.findByText("Ada Lovelace");

    await user.type(box(), text);

    expect(screen.getByText(shown)).toBeInTheDocument();
    expect(screen.queryByText(hidden)).not.toBeInTheDocument();
    expect(screen.getByText("1 of 2 leads")).toBeInTheDocument();
  });

  it("combines with the sequence filter: a lead must match both", async () => {
    const user = userEvent.setup();
    render(<CampaignDetail campaignId="c1" />);
    await screen.findByText("Ada Lovelace");

    await user.type(box(), "acme"); // matches Bob only (company "Acme Works")
    await user.selectOptions(screen.getByLabelText("Filter leads by email sequence status"), "ready");

    expect(screen.queryByText("Bob Builder")).not.toBeInTheDocument();
    expect(screen.getByText("No leads match your search")).toBeInTheDocument();
  });

  it("shows one 'No leads match your search' row and keeps the table header", async () => {
    const user = userEvent.setup();
    render(<CampaignDetail campaignId="c1" />);
    await screen.findByText("Ada Lovelace");

    await user.type(box(), "zzz");

    const table = screen.getByRole("table");
    expect(within(table).getByRole("columnheader", { name: "Name" })).toBeInTheDocument();
    expect(within(table).getAllByRole("row")).toHaveLength(2); // header row + the message row
    expect(within(table).getByText("No leads match your search")).toBeInTheDocument();
    expect(screen.getByText("0 of 2 leads")).toBeInTheDocument();
  });

  it("the x button clears the text and brings every lead and the plain count back", async () => {
    const user = userEvent.setup();
    render(<CampaignDetail campaignId="c1" />);
    await screen.findByText("Ada Lovelace");
    expect(screen.queryByRole("button", { name: "Clear search" })).not.toBeInTheDocument();

    await user.type(box(), "zzz");
    await user.click(screen.getByRole("button", { name: "Clear search" }));

    expect(box()).toHaveValue("");
    expect(screen.getByText("Ada Lovelace")).toBeInTheDocument();
    expect(screen.getByText("Bob Builder")).toBeInTheDocument();
    expect(screen.getByText("2 leads")).toBeInTheDocument();
  });

  it("does not change what the whole-campaign request acts on", async () => {
    mocks.requestAll.mockResolvedValue({ data: { changed_count: 1 } });
    const user = userEvent.setup();
    render(<CampaignDetail campaignId="c1" />);
    await screen.findByText("Ada Lovelace");

    await user.type(box(), "zzz"); // nothing visible, yet the campaign button stays and acts on all
    await user.click(screen.getByRole("button", { name: "Request approval for full campaign" }));

    expect(mocks.requestAll).toHaveBeenCalledWith({ path: { campaign_id: "c1" } });
  });
});

describe("filterLeadsBySearch", () => {
  const leads = [
    lead({ name: "Ada Lovelace", title: null, company_name: null }),
  ] as unknown as CampaignLeadResponse[];

  it("keeps everything for an empty or blank query and copes with missing title and company", () => {
    expect(filterLeadsBySearch(leads, "   ")).toHaveLength(1);
    expect(filterLeadsBySearch(leads, "ada")).toHaveLength(1);
    expect(filterLeadsBySearch(leads, "acme")).toHaveLength(0);
  });
});
