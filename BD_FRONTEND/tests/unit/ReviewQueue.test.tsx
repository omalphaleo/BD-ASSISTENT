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
    lead_title: "CTO",
    company_name: `${name} Corp`,
    warning_count: 0,
    failure_count: 0,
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

  it("uses the full-width fit page and keeps status tables in its fixed-window scroller", async () => {
    // Review uses the available desktop width while the grouped results remain the only scroller.
    const { container } = render(<ReviewQueue />);
    await screen.findByRole("heading", { name: "Ready (2)" });

    const page = container.querySelector(".fit-page.review-queue-page");
    expect(page).toBeInTheDocument();
    const scroller = container.querySelector(".review-queue-page > .fit-scroll");
    expect(scroller).toBeInTheDocument();
    expect(scroller?.querySelectorAll(".data-table")).toHaveLength(3);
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

    expect(await screen.findByRole("alert")).toHaveTextContent("owns the campaign");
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
