/**
 * Component tests for the campaign list screen (task M4-B2).
 *
 * Needed so the table, the empty state and the failure message cannot regress unnoticed. The
 * generated API client is faked, so no request is sent, and every row below is synthetic.
 */
import { render, screen } from "@testing-library/react";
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
    expect(screen.getByText("Awaiting review")).toHaveClass("badge-warn");
    expect(screen.getByText("rep1@example.com")).toBeInTheDocument();
    expect(screen.getByText("31 / 40")).toBeInTheDocument();
    expect(screen.getByText("2026-12-15")).toBeInTheDocument();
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
});
