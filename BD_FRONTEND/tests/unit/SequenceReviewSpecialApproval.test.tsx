/**
 * Component tests for the special-approval request with an optional note (T-247).
 *
 * Needed so the rep's flow cannot regress: "Request special approval" opens a panel and sends
 * nothing, the note is optional, trimmed and counted (max 500), "Close" sends nothing, sending
 * shows "Special approval requested" with the note read-only, Cancel sits on the right right
 * before "Go to campaign leads", and the admin sees the rep's note above Approve and Reject.
 * The generated API client is faked; all data is synthetic.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import SequenceReview from "@/components/review/SequenceReview";

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  request: vi.fn(),
  role: { current: "rep" },
}));

vi.mock("@/lib/review/api", () => ({
  getSequenceSequencesSequenceIdGet: mocks.get,
  editEmailSequencesSequenceIdEmailsStepPatch: vi.fn(),
  rejectSequenceSequencesSequenceIdRejectPost: vi.fn(),
  approveSequenceSequencesSequenceIdApprovePost: vi.fn(),
  sendBackSequenceSequencesSequenceIdSendBackPost: vi.fn(),
  setCheckIgnoredSequencesSequenceIdEmailsStepChecksCheckIgnorePut: vi.fn(),
  undoRejectionSequencesSequenceIdUndoRejectionPost: vi.fn(),
}));
vi.mock("@/lib/campaigns/api", () => ({
  requestApprovalCampaignsSequencesSequenceIdRequestApprovalPost: mocks.request,
}));
vi.mock("@/lib/auth-context", () => ({
  useCurrentUser: () => ({ id: "admin1", role: mocks.role.current }),
}));

/** A synthetic sequence detail with the given status and note. */
function detail(status = "ready", note: string | null = null) {
  return {
    summary: {
      id: "s1",
      campaign_id: "c1",
      campaign_name: "Q1 push",
      status,
      lead_name: "Ada Doe",
      lead_id: "person-1",
      lead_title: "CTO",
      lead_email: "ada@example.com",
      company_name: "Acme",
      warning_count: 0,
      failure_count: 0,
      approval_state: status === "waiting_for_approval" ? "requested" : "not_requested",
      approval_feedback: null,
      approval_request_note: note,
      owner_id: "rep1",
      updated_at: "2026-12-09T10:00:00Z",
    },
    emails: [],
    guidance: null,
  };
}

const PATH = { path: { sequence_id: "s1" } };

describe("special approval request", () => {
  beforeEach(() => {
    Object.values(mocks).forEach((mock) => "mockReset" in mock && mock.mockReset());
    mocks.role.current = "rep";
    mocks.get.mockResolvedValue({ data: detail() });
  });

  it("renames the button, opens the panel without sending, and Close sends nothing", async () => {
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);

    await user.click(await screen.findByRole("button", { name: "Request special approval" }));

    expect(screen.getByLabelText("Note for the admin (optional)")).toBeInTheDocument();
    expect(screen.getByText("0/500")).toBeInTheDocument();
    expect(mocks.request).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Close" }));

    expect(screen.queryByLabelText("Note for the admin (optional)")).not.toBeInTheDocument();
    expect(mocks.request).not.toHaveBeenCalled();
  });

  it("counts the characters and limits the box to 500", async () => {
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);
    await user.click(await screen.findByRole("button", { name: "Request special approval" }));

    const box = screen.getByLabelText("Note for the admin (optional)");
    await user.type(box, "Hello");

    expect(screen.getByText("5/500")).toBeInTheDocument();
    expect(box).toHaveAttribute("maxlength", "500");
  });

  it("Send to admin sends the trimmed note and then shows it read-only", async () => {
    mocks.request.mockResolvedValue({ data: detail("waiting_for_approval", "Needs a custom price") });
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);
    await user.click(await screen.findByRole("button", { name: "Request special approval" }));
    await user.type(screen.getByLabelText("Note for the admin (optional)"), "  Needs a custom price  ");

    await user.click(screen.getByRole("button", { name: "Send to admin" }));

    expect(mocks.request).toHaveBeenCalledWith({ ...PATH, body: { note: "Needs a custom price" } });
    expect(await screen.findByText("Special approval requested")).toBeInTheDocument();
    expect(screen.getByText("Needs a custom price")).toBeInTheDocument();
    expect(screen.queryByLabelText("Note for the admin (optional)")).not.toBeInTheDocument();
  });

  it("Send to admin with an empty note sends no note", async () => {
    mocks.request.mockResolvedValue({ data: detail("waiting_for_approval") });
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);
    await user.click(await screen.findByRole("button", { name: "Request special approval" }));

    await user.click(screen.getByRole("button", { name: "Send to admin" }));

    expect(mocks.request).toHaveBeenCalledWith({ ...PATH, body: undefined });
    expect(await screen.findByText("Special approval requested")).toBeInTheDocument();
  });

  it("is not offered when the lead is not Ready", async () => {
    mocks.get.mockResolvedValue({ data: detail("needs_attention") });
    render(<SequenceReview sequenceId="s1" />);

    await screen.findByText("Ada Doe");

    expect(screen.queryByRole("button", { name: "Request special approval" })).not.toBeInTheDocument();
  });

  it("puts Cancel on the right, right before Go to campaign leads, and only the request on the left", async () => {
    render(<SequenceReview sequenceId="s1" />);

    const request = await screen.findByRole("button", { name: "Request special approval" });
    const cancel = screen.getByRole("button", { name: "Cancel" });
    const back = screen.getByRole("link", { name: "Go to campaign leads" });

    expect(cancel.parentElement).toBe(back.parentElement);
    expect(cancel.parentElement).toHaveClass("review-action-right");
    expect(cancel.nextElementSibling).toBe(back);
    expect(request.closest(".review-action-right")).toBeNull();
    expect(request.parentElement?.querySelectorAll("button")).toHaveLength(1);
  });

  it("admin: shows the rep's note above Approve and Reject, nothing extra without a note", async () => {
    mocks.role.current = "admin";
    mocks.get.mockResolvedValue({ data: detail("waiting_for_approval", "Prospect wants a discount") });
    const { unmount } = render(<SequenceReview sequenceId="s1" />);

    const label = await screen.findByText("Note from the rep");
    const approve = screen.getByRole("button", { name: "Approve" });

    expect(screen.getByText("Prospect wants a discount")).toBeInTheDocument();
    expect(label.compareDocumentPosition(approve) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    unmount();

    mocks.get.mockResolvedValue({ data: detail("waiting_for_approval", null) });
    render(<SequenceReview sequenceId="s1" />);
    await screen.findByRole("button", { name: "Approve" });
    expect(screen.queryByText("Note from the rep")).not.toBeInTheDocument();
  });
});
