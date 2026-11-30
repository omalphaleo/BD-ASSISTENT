/**
 * Component tests for the sequence review screen (task M4-B5).
 *
 * Needed so the three emails with their checks and applied guidance, the edit form that offers
 * AI sections only and sends only what changed, the approve button that stays off while a check
 * failed, the server's refusals, regenerate, undo and the read-only view for managers cannot
 * regress unnoticed. The generated client and the signed-in user are faked, so no request is
 * sent; every email below is synthetic.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import SequenceReview from "@/components/review/SequenceReview";

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  edit: vi.fn(),
  approve: vi.fn(),
  reject: vi.fn(),
  undo: vi.fn(),
  regenerate: vi.fn(),
  role: { current: "rep" },
}));

vi.mock("@/lib/review/api", () => ({
  getSequenceSequencesSequenceIdGet: mocks.get,
  editEmailSequencesSequenceIdEmailsStepPatch: mocks.edit,
  approveSequenceSequencesSequenceIdApprovePost: mocks.approve,
  rejectSequenceSequencesSequenceIdRejectPost: mocks.reject,
  undoApprovalSequencesSequenceIdUndoApprovalPost: mocks.undo,
  regenerateSequenceSequencesSequenceIdRegeneratePost: mocks.regenerate,
}));
vi.mock("@/lib/auth-context", () => ({ useCurrentUser: () => ({ role: mocks.role.current }) }));

function email(step: number, overrides: Record<string, unknown> = {}) {
  return {
    step,
    subject: step === 1 ? "A subject" : null,
    body: `Hi Ada,\n\nOpening ${step}\n\nBest, Rep`,
    ai_sections: step === 1 ? { subject: "A subject", opening: `Opening ${step}` } : { opening: `Opening ${step}` },
    validation_status: "passed",
    checks: [{ check: "length_limits", status: "passed", message: "" }],
    has_history: false,
    ...overrides,
  };
}

function detail(overrides: Record<string, unknown> = {}, status = "ready", emails = [email(1), email(2), email(3)]) {
  return {
    summary: {
      id: "s1",
      campaign_id: "c1",
      campaign_name: "Q1 push",
      status,
      lead_name: "Ada Doe",
      lead_title: "CTO",
      company_name: "Acme",
      warning_count: 0,
      failure_count: 0,
      updated_at: "2026-11-30T10:00:00Z",
    },
    emails,
    guidance: { voice_tone: "warm", size_profile: "mid-market", industry_profile: "IT" },
    ...overrides,
  };
}

describe("SequenceReview", () => {
  beforeEach(() => {
    Object.values(mocks).forEach((mock) => "mockReset" in mock && mock.mockReset());
    mocks.role.current = "rep";
    mocks.get.mockResolvedValue({ data: detail() });
  });

  it("shows the three emails as text with their checks and the applied guidance", async () => {
    render(<SequenceReview sequenceId="s1" />);

    expect(await screen.findByRole("heading", { name: "Ada Doe" })).toBeInTheDocument();
    expect(screen.getByRole("article", { name: "First email" })).toBeInTheDocument();
    expect(screen.getByRole("article", { name: "Follow-up 2" })).toBeInTheDocument();
    expect(screen.getAllByText("Length limits").length).toBe(3);
    expect(screen.getByText("Voice: warm")).toBeInTheDocument();
    expect(screen.getByText("Industry: IT")).toBeInTheDocument();
    expect(screen.getAllByText(/The greeting, call to action and signature are fixed/).length).toBe(3);
  });

  it("renders hostile email text as text, never as HTML", async () => {
    mocks.get.mockResolvedValue({
      data: detail({}, "ready", [email(1, { body: '<img src=x onerror="alert(1)"> hi' })]),
    });
    const { container } = render(<SequenceReview sequenceId="s1" />);
    await screen.findByRole("heading", { name: "Ada Doe" });

    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByText(/<img src=x onerror/)).toBeInTheDocument();
  });

  it("offers AI sections only and sends only the ones that changed", async () => {
    mocks.edit.mockResolvedValue({ data: detail({ emails: [email(1, { ai_sections: { subject: "A subject", opening: "Better" } }), email(2), email(3)] }) });
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);
    const card = await screen.findByRole("article", { name: "First email" });
    const save = screen.getByRole("form", { name: "Edit First email" });
    expect(card).toContainElement(save);
    expect(screen.queryByLabelText("Signature")).not.toBeInTheDocument();
    const saveButton = within(save).getByRole("button", { name: "Save changes" });
    expect(saveButton).toBeDisabled();

    const opening = within(save).getByLabelText("Opening");
    await user.clear(opening);
    await user.type(opening, "Better");
    await user.click(saveButton);

    await waitFor(() =>
      expect(mocks.edit).toHaveBeenCalledWith({
        path: { sequence_id: "s1", step: 1 },
        body: { ai_sections: { opening: "Better" } },
      }),
    );
    expect(await screen.findByText("Saved. The checks ran again.")).toBeInTheDocument();
  });

  it("shows the server's refusal of an edit", async () => {
    mocks.edit.mockResolvedValue({
      data: undefined,
      response: { status: 422 },
      error: { detail: "Only the AI-written sections of this email can be edited" },
    });
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);
    const form = await screen.findByRole("form", { name: "Edit First email" });
    await user.type(within(form).getByLabelText("Opening"), " more");
    await user.click(within(form).getByRole("button", { name: "Save changes" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Only the AI-written sections");
  });

  it("keeps Approve off while a check failed, and explains the Needs attention state", async () => {
    mocks.get.mockResolvedValue({
      data: detail({}, "needs_attention", [email(1, { validation_status: "failed" }), email(2), email(3)]),
    });
    render(<SequenceReview sequenceId="s1" />);

    expect(await screen.findByText(/A check failed twice/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve" })).toBeDisabled();
  });

  it("approves a clean sequence and shows the new state", async () => {
    mocks.approve.mockResolvedValue({ data: detail({}, "approved") });
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);
    await user.click(await screen.findByRole("button", { name: "Approve" }));

    await waitFor(() => expect(mocks.approve).toHaveBeenCalledWith({ path: { sequence_id: "s1" } }));
    expect(await screen.findByText("Approved.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Undo approval" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });

  it("shows a refused approval (409) and loads the fresh results", async () => {
    mocks.approve.mockResolvedValue({
      data: undefined,
      response: { status: 409 },
      error: { detail: "A check failed, so the sequence cannot be approved" },
    });
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);
    await user.click(await screen.findByRole("button", { name: "Approve" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("cannot be approved");
    await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(2));
  });

  it("undoes an approval", async () => {
    mocks.get.mockResolvedValue({ data: detail({}, "approved") });
    mocks.undo.mockResolvedValue({ data: detail({}, "ready") });
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);
    await user.click(await screen.findByRole("button", { name: "Undo approval" }));

    expect(await screen.findByText("Approval undone.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve" })).toBeInTheDocument();
  });

  it("rejects a sequence", async () => {
    mocks.reject.mockResolvedValue({ data: detail({}, "rejected") });
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);
    await user.click(await screen.findByRole("button", { name: "Reject" }));

    expect(await screen.findByText("Rejected.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });

  it("regenerates with the rep's feedback and tells them the page refreshes by itself", async () => {
    mocks.regenerate.mockResolvedValue({ data: detail({}, "generating") });
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);
    await user.type(await screen.findByLabelText(/Guidance for the rewrite/), "  shorter  ");
    await user.click(screen.getByRole("button", { name: "Regenerate" }));

    await waitFor(() =>
      expect(mocks.regenerate).toHaveBeenCalledWith({
        path: { sequence_id: "s1" },
        body: { feedback: "shorter" },
      }),
    );
    expect(await screen.findAllByText(/refreshes by itself/)).not.toHaveLength(0);
  });

  it("is read-only for an admin too: no edit form and no action buttons", async () => {
    mocks.role.current = "admin";
    render(<SequenceReview sequenceId="s1" />);

    expect(await screen.findByRole("article", { name: "First email" })).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Edit First email" })).not.toBeInTheDocument();
    for (const name of ["Approve", "Reject", "Regenerate", "Undo approval"]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
  });

  it("is read-only for a manager: the emails show but no edit form and no buttons", async () => {
    mocks.role.current = "manager";
    render(<SequenceReview sequenceId="s1" />);

    expect(await screen.findByRole("article", { name: "First email" })).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Edit First email" })).not.toBeInTheDocument();
    for (const name of ["Approve", "Reject", "Regenerate", "Undo approval"]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
  });

  it("shows a message when the sequence cannot be loaded", async () => {
    mocks.get.mockResolvedValue({ data: undefined, response: { status: 404 }, error: { detail: "Sequence not found" } });
    render(<SequenceReview sequenceId="s1" />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Sequence not found");
  });
});
