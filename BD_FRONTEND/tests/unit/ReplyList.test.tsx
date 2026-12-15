/**
 * Component tests for the Replies list screen (task M6-B6).
 *
 * Needed so the rows, badges, address-bar filters, paging, empty state and failure message cannot
 * regress unnoticed. The generated API client and the router are faked, so no request is sent;
 * every row below is synthetic.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ReplyList from "@/components/replies/ReplyList";
import type { ReplyFilters } from "@/lib/replies/replies";

const mocks = vi.hoisted(() => ({ list: vi.fn(), campaigns: vi.fn(), replace: vi.fn() }));

vi.mock("@/lib/replies/api", () => ({ listRepliesRepliesGet: mocks.list }));
vi.mock("@/lib/outbox/api", () => ({
  listCampaignsCampaignsGet: mocks.campaigns,
  getOutboxMessageOutboxMessageIdGet: vi.fn(),
  listOutboxOutboxGet: vi.fn(),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: mocks.replace }) }));

const ALL: ReplyFilters = { needsLabel: false, page: 0 };

function reply(overrides: Record<string, unknown> = {}) {
  return {
    reply_id: "r1",
    campaign_id: "c1",
    campaign_name: "Q1 push",
    lead_name: "Jane Doe",
    from_address: "jane@example.com",
    subject: "Re: Hello",
    category: "interested",
    method: "ai",
    confidence: 0.9,
    received_at: "2031-03-10T04:00:00Z",
    handled_at: null,
    needs_attention: false,
    is_simulated: false,
    ...overrides,
  };
}

describe("ReplyList", () => {
  beforeEach(() => {
    mocks.list.mockReset();
    mocks.replace.mockReset();
    mocks.campaigns.mockReset();
    mocks.campaigns.mockResolvedValue({ data: { items: [{ id: "c1", name: "Q1 push" }] } });
  });

  it("shows each reply with category, state and a link to its detail", async () => {
    mocks.list.mockResolvedValue({
      data: {
        items: [
          reply(),
          reply({ reply_id: "r2", category: "unclear", needs_attention: true, is_simulated: true }),
        ],
        total: 2,
        limit: 50,
        offset: 0,
      },
    });
    render(<ReplyList filters={ALL} />);

    const links = await screen.findAllByRole("link", { name: /Re: Hello/ });
    expect(links[0]).toHaveAttribute("href", "/replies/r1");
    // The category names also appear as options of the Category filter, so pick the badge span.
    const badge = (text: string) =>
      screen.getAllByText(text).find((element) => element.tagName === "SPAN");
    expect(badge("Interested")).toHaveClass("badge-ok");
    expect(badge("Unclear")).toHaveClass("badge-warn");
    // The unclear, simulated reply (r2) shows "Needs a label" as its state; r1 is "Not handled".
    expect(badge("Needs a label")).toBeInTheDocument();
    expect(badge("Not handled")).toBeInTheDocument();
    expect(badge("Simulated")).toBeInTheDocument();
  });

  it("asks the API for the filters given, mapping Not handled to handled=false", async () => {
    mocks.list.mockResolvedValue({ data: { items: [], total: 0, limit: 50, offset: 0 } });
    render(
      <ReplyList
        filters={{ campaign: "c1", category: "not_now", status: "open", needsLabel: true, page: 1 }}
      />,
    );
    await screen.findByText("No replies match these filters.");
    expect(mocks.list).toHaveBeenCalledWith({
      query: {
        campaign_id: "c1",
        category: "not_now",
        handled: false,
        needs_attention: true,
        limit: 50,
        offset: 50,
      },
    });
  });

  it("writes a changed filter to the address bar and returns to the first page", async () => {
    mocks.list.mockResolvedValue({ data: { items: [reply()], total: 1, limit: 50, offset: 0 } });
    render(<ReplyList filters={{ needsLabel: false, page: 2 }} />);
    // "Interested" is both a filter option and the row's badge: wait for the row's link instead.
    await screen.findAllByRole("link", { name: /Re: Hello/ });

    await userEvent.selectOptions(screen.getByLabelText("Status"), "handled");
    expect(mocks.replace).toHaveBeenCalledWith("/replies?status=handled");
  });

  it("pages forward when there are more rows than one page", async () => {
    mocks.list.mockResolvedValue({
      data: { items: [reply()], total: 120, limit: 50, offset: 0 },
    });
    render(<ReplyList filters={ALL} />);
    await screen.findByText("1–50 of 120");

    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(mocks.replace).toHaveBeenCalledWith("/replies?page=1");
  });

  it("shows the failure message when the list cannot be loaded", async () => {
    mocks.list.mockResolvedValue({ response: { status: 500 } });
    render(<ReplyList filters={ALL} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong");
  });
});
