/**
 * Component tests for the sequence review screen (collapsible accordion + scoped per-email AI).
 *
 * Needed so collapsed-by-default accordion behavior, single-email expansion, scoped per-email /
 * per-field AI editing (with isolated per-email chat state and undo), aligned checks, applied
 * guidance, save/approve/reject/regenerate/undo actions and read-only role guards cannot regress.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import SequenceReview from "@/components/review/SequenceReview";

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  edit: vi.fn(),
  assist: vi.fn(),
  approve: vi.fn(),
  reject: vi.fn(),
  undo: vi.fn(),
  role: { current: "rep" },
}));

vi.mock("@/lib/review/api", () => ({
  getSequenceSequencesSequenceIdGet: mocks.get,
  editEmailSequencesSequenceIdEmailsStepPatch: mocks.edit,
  assistEmailSequencesSequenceIdEmailsStepAiAssistPost: mocks.assist,
  approveSequenceSequencesSequenceIdApprovePost: mocks.approve,
  rejectSequenceSequencesSequenceIdRejectPost: mocks.reject,
  undoApprovalSequencesSequenceIdUndoApprovalPost: mocks.undo,
}));
vi.mock("@/lib/auth-context", () => ({ useCurrentUser: () => ({ role: mocks.role.current }) }));

function email(step: number, overrides: Record<string, unknown> = {}) {
  return {
    step,
    subject: step === 1 ? "A subject" : null,
    body: `Hi Ada,\n\nOpening ${step}\n\nBest, Rep`,
    ai_sections:
      step === 1
        ? { subject: "A subject", opening: `Opening ${step}` }
        : { opening: `Opening ${step}` },
    validation_status: "passed",
    checks: [{ check: "length_limits", status: "passed", message: "" }],
    has_history: false,
    ...overrides,
  };
}

function detail(
  overrides: Record<string, unknown> = {},
  status = "ready",
  emails = [email(1), email(2), email(3)],
) {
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
      drafts_approved: true,
      updated_at: "2026-11-30T10:00:00Z",
    },
    emails,
    guidance: { voice_tone: "warm", size_profile: "mid-market", industry_profile: "IT" },
    ...overrides,
  };
}

async function expandEmail(user: ReturnType<typeof userEvent.setup>, stepName: string) {
  const card = await screen.findByRole("article", { name: stepName });
  const trigger = within(card).getByRole("button", { expanded: false });
  await user.click(trigger);
  return card;
}

describe("SequenceReview", () => {
  beforeEach(() => {
    Object.values(mocks).forEach((mock) => "mockReset" in mock && mock.mockReset());
    mocks.role.current = "rep";
    mocks.get.mockResolvedValue({ data: detail() });
  });

  it("renders emails collapsed by default with summary headers, and expands only the clicked item", async () => {
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);

    expect(await screen.findByRole("heading", { name: "Ada Doe" })).toBeInTheDocument();
    // The lead's email is shown and the name opens the profile in a new tab (T-345).
    expect(screen.getByText("ada@example.com")).toBeInTheDocument();
    const profileLink = screen.getByRole("link", { name: "Ada Doe" });
    expect(profileLink).toHaveAttribute("href", "/leads/person-1");
    expect(profileLink).toHaveAttribute("target", "_blank");
    const guidance = screen.getByRole("region", { name: "Writing guidance" });
    expect(guidance).toHaveTextContent("Voice");
    expect(guidance).toHaveTextContent("warm");
    expect(guidance).toHaveTextContent("Industry");
    expect(guidance).toHaveTextContent("IT");

    const firstCard = screen.getByRole("article", { name: "First email" });
    const secondCard = screen.getByRole("article", { name: "Follow-up 1" });
    const thirdCard = screen.getByRole("article", { name: "Follow-up 2" });

    // All three start collapsed: summary visible, bodies/forms hidden.
    expect(within(firstCard).getByText("To Ada Doe")).toBeInTheDocument();
    expect(within(firstCard).getByText("A subject")).toBeInTheDocument();
    expect(within(firstCard).getByText("1/1 passed")).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Edit First email" })).not.toBeInTheDocument();
    expect(screen.queryByText("Length limits")).not.toBeInTheDocument();

    // Expanding First email shows only First email's content and checks in the two-row layout.
    await user.click(within(firstCard).getByRole("button", { expanded: false }));
    expect(within(firstCard).getByRole("button", { expanded: true })).toBeInTheDocument();
    expect(within(secondCard).getByRole("button", { expanded: false })).toBeInTheDocument();
    expect(within(thirdCard).getByRole("button", { expanded: false })).toBeInTheDocument();
    const topRow = within(firstCard).getByTestId("email-row-top-1");
    expect(within(topRow).getByText(/Opening 1/)).toBeInTheDocument();
    expect(within(topRow).getByText("Length limits")).toBeInTheDocument();
    const bottomRow = within(firstCard).getByTestId("email-row-bottom-1");
    expect(within(bottomRow).getByRole("form", { name: "Edit First email" })).toBeInTheDocument();
    expect(
      within(bottomRow).getByRole("complementary", { name: "AI assistant for First email" }),
    ).toBeInTheDocument();
    expect(screen.getAllByText("Length limits")).toHaveLength(1);
    expect(screen.queryByRole("form", { name: "Edit Follow-up 1" })).not.toBeInTheDocument();

    // Clicking Follow-up 1 collapses First email and expands only Follow-up 1 with same 2-row layout.
    await user.click(within(secondCard).getByRole("button", { expanded: false }));
    expect(within(firstCard).getByRole("button", { expanded: false })).toBeInTheDocument();
    expect(within(secondCard).getByRole("button", { expanded: true })).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Edit First email" })).not.toBeInTheDocument();
    const secondTop = within(secondCard).getByTestId("email-row-top-2");
    expect(within(secondTop).getByText("Length limits")).toBeInTheDocument();
    const secondBottom = within(secondCard).getByTestId("email-row-bottom-2");
    expect(within(secondBottom).getByRole("form", { name: "Edit Follow-up 1" })).toBeInTheDocument();
    expect(
      within(secondBottom).getByRole("complementary", { name: "AI assistant for Follow-up 1" }),
    ).toBeInTheDocument();
  });

  it("renders hostile email text as text, never as HTML", async () => {
    mocks.get.mockResolvedValue({
      data: detail({}, "ready", [email(1, { body: '<img src=x onerror="alert(1)"> hi' })]),
    });
    const user = userEvent.setup();
    const { container } = render(<SequenceReview sequenceId="s1" />);
    await expandEmail(user, "First email");

    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByText(/<img src=x onerror/)).toBeInTheDocument();
  });

  it("offers AI sections only and sends only the ones that changed", async () => {
    mocks.edit.mockResolvedValue({
      data: detail({
        emails: [
          email(1, { ai_sections: { subject: "A subject", opening: "Better" } }),
          email(2),
          email(3),
        ],
      }),
    });
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);
    const card = await expandEmail(user, "First email");
    const save = within(card).getByRole("form", { name: "Edit First email" });
    expect(screen.queryByLabelText("Signature")).not.toBeInTheDocument();
    const saveButton = within(save).getByRole("button", { name: "Save changes" });
    expect(saveButton).toBeDisabled();

    const opening = within(save).getByLabelText(/^Opening/);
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

  it("scopes the AI chatbot strictly to the active email and selected field, with isolated chat state and undo", async () => {
    mocks.assist.mockResolvedValue({
      data: {
        reply: "Tightened the subject line.",
        suggested_sections: { subject: "Shorter subject" },
      },
    });
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);
    const firstCard = await expandEmail(user, "First email");

    // Scope AI chatbot specifically to Subject of First email.
    const assistant = within(firstCard).getByRole("complementary", {
      name: "AI assistant for First email",
    });
    await user.click(within(assistant).getByRole("button", { name: "Subject" }));
    await user.type(
      within(assistant).getByLabelText("Ask AI about First email"),
      "Make it punchier",
    );
    await user.click(within(assistant).getByRole("button", { name: "Ask AI" }));

    await waitFor(() =>
      expect(mocks.assist).toHaveBeenCalledWith({
        path: { sequence_id: "s1", step: 1 },
        body: {
          instruction: "Make it punchier",
          target_fields: ["subject"],
          current_sections: { subject: "A subject", opening: "Opening 1" },
          history: [],
        },
      }),
    );

    const form = within(firstCard).getByRole("form", { name: "Edit First email" });
    expect(within(form).getByLabelText(/^Subject/)).toHaveValue("Shorter subject");
    expect(within(form).getByLabelText(/^Opening/)).toHaveValue("Opening 1");
    expect(within(assistant).getByText("Tightened the subject line.")).toBeInTheDocument();

    // Switching to Follow-up 1 has an empty isolated chat thread.
    const secondCard = await expandEmail(user, "Follow-up 1");
    const secondAssistant = within(secondCard).getByRole("complementary", {
      name: "AI assistant for Follow-up 1",
    });
    expect(within(secondAssistant).queryByText("Tightened the subject line.")).not.toBeInTheDocument();
    expect(within(secondCard).getByLabelText(/^Opening/)).toHaveValue("Opening 2");

    // Switching back preserves First email's chat and supports Undo AI edit.
    await expandEmail(user, "First email");
    const reopenedFirst = screen.getByRole("article", { name: "First email" });
    expect(within(reopenedFirst).getByText("Tightened the subject line.")).toBeInTheDocument();
    await user.click(within(reopenedFirst).getByRole("button", { name: "Undo AI edit" }));
    expect(within(reopenedFirst).getByLabelText(/^Subject/)).toHaveValue("A subject");
  });

  it("shows the server's refusal of an edit", async () => {
    mocks.edit.mockResolvedValue({
      data: undefined,
      response: { status: 422 },
      error: { detail: "Only the AI-written sections of this email can be edited" },
    });
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);
    await expandEmail(user, "First email");
    const form = await screen.findByRole("form", { name: "Edit First email" });
    await user.type(within(form).getByLabelText(/^Opening/), " more");
    await user.click(within(form).getByRole("button", { name: "Save changes" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Only the AI-written sections");
  });

  it("keeps Approve off until the admin approved the drafts, and says why", async () => {
    const unsigned = detail();
    unsigned.summary.drafts_approved = false;
    mocks.get.mockResolvedValue({ data: unsigned });
    render(<SequenceReview sequenceId="s1" />);

    expect(await screen.findByText(/Waiting for the admin to review/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve" })).toBeDisabled();
  });

  it("keeps Approve off while a check failed, and explains the Needs attention state", async () => {
    mocks.get.mockResolvedValue({
      data: detail({}, "needs_attention", [
        email(1, { validation_status: "failed" }),
        email(2),
        email(3),
      ]),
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

  it("cancels a sequence: calls the reject endpoint and shows the Cancelled status", async () => {
    // The API value is still "rejected"; the screen words it "Cancelled" (T-272).
    mocks.reject.mockResolvedValue({ data: detail({}, "rejected") });
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);
    await user.click(await screen.findByRole("button", { name: "Cancel" }));

    expect(mocks.reject).toHaveBeenCalled();
    expect(await screen.findByText("Cancelled.")).toBeInTheDocument();
    expect(screen.getByText("Cancelled", { selector: ".badge" })).toBeInTheDocument();
    expect(screen.queryByText("Rejected")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });

  it("does not render the Write them again / Regenerate section while keeping Approve, Cancel, and the campaign link", async () => {
    render(<SequenceReview sequenceId="s1" />);

    expect(await screen.findByRole("button", { name: "Approve" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument();
    // The bottom link now opens the campaign page, not the review queue (T-272).
    expect(screen.getByRole("link", { name: "Go to campaign leads" })).toHaveAttribute(
      "href",
      "/campaigns/c1",
    );
    expect(screen.queryByRole("link", { name: "Back to the review queue" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Write them again" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Regenerate" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Guidance for the rewrite/)).not.toBeInTheDocument();
  });

  it("lets an admin edit and use the AI assistant like a rep, but not approve, cancel or undo", async () => {
    mocks.role.current = "admin";
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);

    await expandEmail(user, "First email");
    expect(screen.getByRole("form", { name: "Edit First email" })).toBeInTheDocument();
    expect(
      screen.getByRole("complementary", { name: "AI assistant for First email" }),
    ).toBeInTheDocument();
    for (const name of ["Approve", "Cancel", "Undo approval"]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
  });

  it("is read-only for a manager: the emails show but no edit form and no buttons", async () => {
    mocks.role.current = "manager";
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);

    await expandEmail(user, "First email");
    expect(screen.queryByRole("form", { name: "Edit First email" })).not.toBeInTheDocument();
    expect(
      screen.queryByRole("complementary", { name: "AI assistant for First email" }),
    ).not.toBeInTheDocument();
    for (const name of ["Approve", "Cancel", "Undo approval"]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
  });

  it("shows a message when the sequence cannot be loaded", async () => {
    mocks.get.mockResolvedValue({
      data: undefined,
      response: { status: 404 },
      error: { detail: "Sequence not found" },
    });
    render(<SequenceReview sequenceId="s1" />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Sequence not found");
  });
});
